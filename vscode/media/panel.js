'use strict';
const vscode = acquireVsCodeApi();
const $ = id => document.getElementById(id);
let busy = false;
function message(kind, text) {
  const welcome = document.querySelector('.welcome'); if (welcome) welcome.remove();
  const node = document.createElement('div'); node.className = 'message ' + kind;
  const label = document.createElement('b'); label.textContent = { user: 'You', assistant: 'Kaal Assist', tool: 'Workspace tool', error: 'Error', notice: 'Notice' }[kind] || kind;
  const content = document.createElement('span'); content.textContent = text;
  node.append(label, content); $('transcript').append(node); node.scrollIntoView({ block: 'end' });
}
function setBusy(value, text) {
  busy = value; $('send').disabled = value; $('stop').disabled = !value; $('provider').disabled = value;
  $('refresh').disabled = value; $('key').disabled = value || $('provider').value === 'ollama'; $('mode').disabled = value;
  $('status').textContent = text || (value ? 'Working…' : 'Ready');
}
$('provider').onchange = () => { $('transcript').replaceChildren(); vscode.postMessage({ type: 'provider', provider: $('provider').value }); };
$('key').onclick = () => vscode.postMessage({ type: 'key' });
$('refresh').onclick = () => vscode.postMessage({ type: 'models' });
$('model').onchange = () => vscode.postMessage({ type: 'model', model: $('model').value });
$('stop').onclick = () => vscode.postMessage({ type: 'stop' });
$('clear').onclick = () => { vscode.postMessage({ type: 'clear' }); $('transcript').replaceChildren(); $('usage').textContent = ''; };
$('send').onclick = () => {
  const prompt = $('prompt').value.trim(); if (!prompt || busy) return;
  message('user', prompt); $('prompt').value = ''; setBusy(true, 'Starting…');
  vscode.postMessage({ type: 'chat', prompt, model: $('model').value, mode: $('mode').value,
    includeContext: $('context').checked, allowCommands: $('commands').checked });
};
$('prompt').onkeydown = e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $('send').click(); } };
window.addEventListener('message', ({ data }) => {
  if (data.type === 'state') {
    $('provider').value = data.provider; $('model').value = data.model;
    $('models').replaceChildren(...data.models.map(m => { const option = document.createElement('option'); option.value = m.id; option.textContent = m.name; return option; }));
    $('key').textContent = data.provider === 'ollama' ? 'No key needed' : data.hasKey ? 'Update API key' : 'Add API key'; $('key').disabled = data.provider === 'ollama' || busy;
  } else if (data.type === 'busy') setBusy(data.busy, data.text);
  else if (data.type === 'error') { message('error', data.text); setBusy(false); }
  else if (data.type === 'prefill') { $('prompt').value = data.prompt; $('mode').value = data.mode; $('prompt').focus(); }
  else if (data.type === 'event') {
    if (data.event === 'assistant') message('assistant', data.text);
    else if (data.event === 'tool') message('tool', data.name + ' ' + JSON.stringify(data.arguments));
    else if (data.event === 'tool_result' && data.result?.error) message('notice', data.result.error);
    else if (data.event === 'notice') message('notice', data.text);
    else if (data.event === 'status') $('status').textContent = 'Working · step ' + data.step + ' / ' + data.max_steps;
    else if (data.event === 'usage') $('usage').textContent = data.requests + ' request(s) · ' + data.input_tokens + ' input + ' + data.output_tokens + ' output tokens';
  }
});
vscode.postMessage({ type: 'ready' });
