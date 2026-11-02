'use strict';
const vscode = require('vscode');
const fs = require('node:fs');
const path = require('node:path');
const readline = require('node:readline');
const { spawn } = require('node:child_process');
const crypto = require('node:crypto');
const { workspacePath, unchanged } = require('./lib/paths');
const PROVIDERS = ['gemini', 'anthropic', 'openai', 'ollama'];
const LABELS = { gemini: 'Google Gemini', anthropic: 'Claude / Anthropic', openai: 'OpenAI / Codex API', ollama: 'Ollama (local)' };

class Assistant {
  constructor(context) {
    this.context = context;
    this.provider = context.globalState.get('provider', 'gemini');
    this.models = [];
    this.history = [];
    this.children = new Set();
    this.active = null;
    this.generation = 0;
    this.previews = new Map();
    this.disposed = false;
    this.previewProvider = vscode.workspace.registerTextDocumentContentProvider('kaal-preview', {
      provideTextDocumentContent: uri => this.previews.get(uri.toString()) || ''
    });
    context.subscriptions.push(this.previewProvider, { dispose: () => this.dispose() });
  }
  post(message) { if (this.view) this.view.webview.postMessage(message); }
  async state() {
    const hasKey = this.provider === 'ollama' || !!(await this.context.secrets.get('key.' + this.provider));
    this.post({ type: 'state', provider: this.provider, providers: LABELS, models: this.models,
      model: this.context.globalState.get('model.' + this.provider, ''), hasKey });
  }
  async resolveWebviewView(view) {
    this.view = view;
    view.webview.options = { enableScripts: true, localResourceRoots: [this.context.extensionUri] };
    const nonce = crypto.randomBytes(18).toString('base64');
    const uri = file => view.webview.asWebviewUri(vscode.Uri.joinPath(this.context.extensionUri, 'media', file)).toString();
    view.webview.html = fs.readFileSync(path.join(this.context.extensionPath, 'media/panel.html'), 'utf8')
      .replaceAll('{{CSP}}', view.webview.cspSource).replaceAll('{{NONCE}}', nonce)
      .replaceAll('{{CSS}}', uri('panel.css')).replaceAll('{{JS}}', uri('panel.js'));
    view.webview.onDidReceiveMessage(message => this.receive(message).catch(error => this.post({ type: 'error', text: error.message })), null, this.context.subscriptions);
  }
  async receive(message) {
    if (!message || typeof message.type !== 'string') return;
    if (message.type === 'ready') return this.state();
    if (message.type === 'provider' && PROVIDERS.includes(message.provider)) {
      this.stop(); this.provider = message.provider; this.models = []; this.history = [];
      await this.context.globalState.update('provider', this.provider); return this.state();
    }
    if (message.type === 'key') return this.setKey(this.provider);
    if (message.type === 'models') return this.refresh();
    if (message.type === 'model' && typeof message.model === 'string' && message.model.length <= 200) {
      return this.context.globalState.update('model.' + this.provider, message.model);
    }
    if (message.type === 'stop') return this.stop();
    if (message.type === 'clear') { this.stop(); this.history = []; return; }
    if (message.type === 'chat') return this.chat(message);
  }
  async setKey(provider) {
    if (!provider) provider = await vscode.window.showQuickPick(PROVIDERS.filter(p => p !== 'ollama'), { placeHolder: 'Choose the API key provider' });
    if (!provider || provider === 'ollama') return;
    const key = await vscode.window.showInputBox({ title: 'Kaal Assist — ' + LABELS[provider], password: true,
      prompt: 'Enter the provider API key. Stored in VS Code SecretStorage; API usage uses this provider account.', ignoreFocusOut: true });
    if (key === undefined) return;
    if (!key.trim()) throw new Error('The API key cannot be empty. Use Remove Provider API Key to delete a saved key.');
    await this.context.secrets.store('key.' + provider, key.trim());
    if (provider === this.provider) { await this.state(); await this.refresh(); }
  }
  async removeKey() {
    const provider = await vscode.window.showQuickPick(PROVIDERS.filter(p => p !== 'ollama'), { placeHolder: 'Remove which saved API key?' });
    if (provider) { await this.context.secrets.delete('key.' + provider); await this.state(); }
  }
  python() {
    const configured = vscode.workspace.getConfiguration('kaalAssist').get('pythonPath', '');
    return configured ? { command: configured, args: [] } : process.platform === 'win32'
      ? { command: 'py', args: ['-3'] } : { command: 'python3', args: [] };
  }
  backend(request, onEvent) {
    const python = this.python();
    const bundled = path.join(this.context.extensionPath, 'backend', 'bridge.py');
    const script = fs.existsSync(bundled) ? bundled : path.join(this.context.extensionPath, '..', 'backend', 'bridge.py');
    const child = spawn(python.command, [...python.args, '-u', script], { stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true });
    this.children.add(child);
    const lines = readline.createInterface({ input: child.stdout });
    let chain = Promise.resolve();
    let complete = false;
    let failure = null;
    let resolvePromise, rejectPromise;
    const promise = new Promise((resolve, reject) => { resolvePromise = resolve; rejectPromise = reject; });
    const clean = () => { this.children.delete(child); lines.close(); };
    child.stdin.on('error', () => {});
    child.stderr.on('data', () => {}); // Provider keys and tracebacks never go to a shared output channel.
    child.on('error', () => { failure = new Error('Could not start Python 3.9+. Configure Kaal Assist: Python Path in IDE settings.'); });
    lines.on('line', line => {
      chain = chain.then(async () => {
        const event = JSON.parse(line);
        if (event.event === 'error') { failure = new Error(event.text); return; }
        if (event.event === 'done' || event.event === 'models') complete = true;
        await onEvent(event, response => { if (!child.killed && child.stdin.writable) child.stdin.write(JSON.stringify(response) + '\n'); });
      }).catch(error => { failure = error; child.kill(); });
    });
    child.on('close', () => chain.finally(() => {
      clean();
      if (failure) rejectPromise(failure);
      else if (complete) resolvePromise();
      else rejectPromise(new Error(child.killed ? 'Stopped.' : 'The backend stopped before returning a response.'));
    }));
    child.stdin.write(JSON.stringify(request) + '\n');
    return { child, promise };
  }
  async refresh() {
    const provider = this.provider;
    const key = provider === 'ollama' ? '' : await this.context.secrets.get('key.' + provider) || '';
    this.post({ type: 'busy', busy: true, text: 'Discovering models…' });
    try {
      const task = this.backend({ op: 'models', provider, api_key: key,
        base_url: vscode.workspace.getConfiguration('kaalAssist').get('ollamaUrl', '') }, async event => {
        if (event.event === 'models' && provider === this.provider) {
          this.models = event.models;
          if (event.base_url) this.localUrl = event.base_url;
          let chosen = this.context.globalState.get('model.' + provider, '');
          if (!event.models.some(m => m.id === chosen) && event.models.length) {
            chosen = (event.models.find(m => m.id === 'kaal-qwen2.5-coder:1.5b') || event.models.find(m => m.id.includes('flash') && !m.id.includes('preview')) || event.models[0]).id;
            await this.context.globalState.update('model.' + provider, chosen);
          }
          await this.state();
        }
      });
      await task.promise;
    } finally { this.post({ type: 'busy', busy: !!this.active }); }
  }
  workspace() {
    const editor = vscode.window.activeTextEditor;
    return (editor && vscode.workspace.getWorkspaceFolder(editor.document.uri)) || vscode.workspace.workspaceFolders?.[0];
  }
  async chat(message) {
    if (this.active) throw new Error('Stop the current task before starting another.');
    if (!vscode.workspace.isTrusted) throw new Error('Trust the project before using workspace tools.');
    const folder = this.workspace();
    if (!folder || folder.uri.scheme !== 'file') throw new Error('Open a local project folder first.');
    const prompt = typeof message.prompt === 'string' ? message.prompt.trim() : '';
    if (!prompt) return;
    const model = typeof message.model === 'string' ? message.model : '';
    const selected = this.models.find(m => m.id === model);
    if (message.mode === 'agent' && selected?.tool_call === false) throw new Error('This local model does not advertise tool support. Choose Ask mode or a tool-capable model.');
    const provider = this.provider;
    const key = provider === 'ollama' ? '' : await this.context.secrets.get('key.' + provider) || '';
    const editor = vscode.window.activeTextEditor;
    let context = '';
    if (message.includeContext && editor && vscode.workspace.getWorkspaceFolder(editor.document.uri)?.uri.toString() === folder.uri.toString()) {
      const selection = editor.selection;
      context = vscode.workspace.asRelativePath(editor.document.uri) + '\n' +
        (selection.isEmpty ? editor.document.getText().slice(0, 16000) : editor.document.getText(selection).slice(0, 16000));
    }
    const config = vscode.workspace.getConfiguration('kaalAssist');
    const generation = ++this.generation;
    this.post({ type: 'busy', busy: true, text: 'Starting…' });
    const task = this.backend({ op: 'chat', provider, model, api_key: key, workspace: folder.uri.fsPath,
      prompt, history: this.history, context, mode: message.mode === 'agent' ? 'agent' : 'ask',
      allow_commands: message.allowCommands === true, use_tools: selected?.tool_call !== false,
      base_url: this.localUrl || config.get('ollamaUrl', ''), max_steps: config.get('maxSteps', 8),
      max_output_tokens: config.get('maxOutputTokens', 4096) }, async (event, reply) => {
      if (generation !== this.generation) { if (event.event === 'permission') reply({ id: event.id, approved: false }); return; }
      if (event.event === 'permission') {
        let approved = false;
        try {
          if (event.action === 'write') approved = await this.review(folder.uri.fsPath, event.change, generation);
          else if (event.action === 'command') approved = await vscode.window.showInformationMessage(
            'Run in ' + folder.name + '?\n' + event.argv.map(a => JSON.stringify(a)).join(' '), { modal: true }, 'Run') === 'Run';
        } catch (error) { this.post({ type: 'error', text: error.message }); }
        reply({ id: event.id, approved: approved && generation === this.generation });
      } else {
        this.post({ type: 'event', ...event });
        if (event.event === 'done') {
          this.history.push({ role: 'user', content: prompt }, { role: 'assistant', content: event.text });
          this.history = this.history.slice(-16);
        }
      }
    });
    this.active = task.child;
    try { await task.promise; }
    finally { if (generation === this.generation) { this.active = null; this.post({ type: 'busy', busy: false }); } }
  }
  async review(root, change, generation) {
    const target = await workspacePath(root, change.path);
    const uri = vscode.Uri.file(target);
    const dirty = () => vscode.workspace.textDocuments.some(d => d.uri.toString() === uri.toString() && d.isDirty);
    if (dirty()) throw new Error('Save or discard your unsaved edits to ' + change.path + ' before accepting an AI change.');
    if (!await unchanged(target, change)) throw new Error('The file changed since it was read. The assistant must read it again.');
    const id = crypto.randomBytes(12).toString('hex');
    const before = vscode.Uri.parse('kaal-preview:/' + id + '/before/' + encodeURIComponent(change.path));
    const after = vscode.Uri.parse('kaal-preview:/' + id + '/after/' + encodeURIComponent(change.path));
    this.previews.set(before.toString(), change.before);
    this.previews.set(after.toString(), change.content);
    while (this.previews.size > 32) this.previews.delete(this.previews.keys().next().value);
    await vscode.commands.executeCommand('vscode.diff', before, after, 'Kaal Assist — ' + change.path, { preview: true });
    const answer = await vscode.window.showInformationMessage('Apply the proposed change to ' + change.path + '?', 'Apply', 'Reject');
    if (answer !== 'Apply' || generation !== this.generation || !this.active || this.active.killed) return false;
    await workspacePath(root, change.path); // Recheck symlinks after review.
    if (dirty() || !await unchanged(target, change)) throw new Error('The file changed during review. No changes applied.');
    const edit = new vscode.WorkspaceEdit();
    if (change.existed) {
      const document = await vscode.workspace.openTextDocument(uri);
      edit.replace(uri, new vscode.Range(document.positionAt(0), document.positionAt(document.getText().length)), change.content);
    } else { edit.createFile(uri, { overwrite: false }); edit.insert(uri, new vscode.Position(0, 0), change.content); }
    if (!await vscode.workspace.applyEdit(edit)) return false;
    const document = await vscode.workspace.openTextDocument(uri);
    if (!await document.save()) throw new Error('The edit is in the editor, but saving failed. Save it before continuing.');
    return true;
  }
  stop() { this.generation++; for (const child of this.children) {
    if (process.platform === 'win32' && child.pid) spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' });
    else child.kill();
  } this.active = null; this.post({ type: 'busy', busy: false }); }
  dispose() { this.disposed = true; this.stop(); this.previews.clear(); }
  async open(prompt, mode = 'ask') {
    await vscode.commands.executeCommand('workbench.view.extension.kaalAssist');
    await vscode.commands.executeCommand('kaalAssist.chat.focus');
    if (prompt) this.post({ type: 'prefill', prompt, mode });
  }
}

function activate(context) {
  const assistant = new Assistant(context);
  context.subscriptions.push(vscode.window.registerWebviewViewProvider('kaalAssist.chat', assistant, { webviewOptions: { retainContextWhenHidden: true } }),
    vscode.commands.registerCommand('kaalAssist.open', () => assistant.open()),
    vscode.commands.registerCommand('kaalAssist.setKey', () => assistant.setKey().catch(e => vscode.window.showErrorMessage(e.message))),
    vscode.commands.registerCommand('kaalAssist.removeKey', () => assistant.removeKey()),
    vscode.commands.registerCommand('kaalAssist.explain', () => assistant.open('Explain the selected code and point out any likely bugs.')),
    vscode.commands.registerCommand('kaalAssist.fix', () => assistant.open('Inspect the selected code, fix the problem, and explain the change.', 'agent')));
}
module.exports = { activate, deactivate() {} };
