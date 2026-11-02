package com.kaal.assist;

import com.google.gson.*;
import com.intellij.credentialStore.CredentialAttributes;
import com.intellij.diff.DiffContentFactory;
import com.intellij.diff.DiffManager;
import com.intellij.diff.DiffRequestPanel;
import com.intellij.diff.requests.SimpleDiffRequest;
import com.intellij.ide.passwordSafe.PasswordSafe;
import com.intellij.ide.util.PropertiesComponent;
import com.intellij.openapi.Disposable;
import com.intellij.openapi.application.ApplicationManager;
import com.intellij.openapi.application.PathManager;
import com.intellij.openapi.command.WriteCommandAction;
import com.intellij.openapi.editor.Document;
import com.intellij.openapi.editor.Editor;
import com.intellij.openapi.fileEditor.FileDocumentManager;
import com.intellij.openapi.fileEditor.FileEditorManager;
import com.intellij.openapi.fileTypes.FileTypeManager;
import com.intellij.openapi.project.Project;
import com.intellij.openapi.ui.DialogWrapper;
import com.intellij.openapi.ui.Messages;
import com.intellij.openapi.vfs.*;
import com.intellij.util.ui.JBUI;
import org.jetbrains.annotations.Nullable;

import javax.swing.*;
import java.awt.*;
import java.awt.event.ActionEvent;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.MessageDigest;
import java.util.*;
import java.util.List;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;

public final class AssistPanel extends JPanel implements Disposable {
    private static final Gson JSON = new Gson();
    private static final String[] IDS = {"gemini", "anthropic", "openai", "ollama"};
    private static final String[] LABELS = {"Google Gemini", "Claude / Anthropic", "OpenAI / Codex API", "Ollama (local)"};
    private final Project project;
    private final PropertiesComponent prefs = PropertiesComponent.getInstance();
    private final ExecutorService worker = Executors.newSingleThreadExecutor(r -> {
        Thread t = new Thread(r, "Kaal Assist backend"); t.setDaemon(true); return t;
    });
    private final JComboBox<String> providers = new JComboBox<>(LABELS);
    private final JComboBox<String> models = new JComboBox<>();
    private final JComboBox<String> mode = new JComboBox<>(new String[]{"Ask · read project", "Agent · review edits"});
    private final JTextArea transcript = new JTextArea();
    private final JTextArea prompt = new JTextArea(4, 25);
    private final JCheckBox includeContext = new JCheckBox("Include active file / selection", true);
    private final JCheckBox allowCommands = new JCheckBox("Allow commands (ask each time)", false);
    private final JButton send = new JButton("Send"), stop = new JButton("Stop"), refresh = new JButton("Refresh models");
    private final JButton key = new JButton("API key"), removeKey = new JButton("Remove key"), clear = new JButton("New chat");
    private final JLabel status = new JLabel("Ready"), usage = new JLabel(" ");
    private final List<JsonObject> history = new ArrayList<>();
    private final Map<String, Boolean> toolSupport = new HashMap<>();
    private volatile Process active;
    private volatile boolean disposed;
    private volatile AtomicBoolean cancelled = new AtomicBoolean();
    private String discoveredUrl = "";

    public AssistPanel(Project project) {
        super(new BorderLayout(0, 8));
        this.project = project;
        setBorder(JBUI.Borders.empty(10));
        models.setEditable(true);
        String selected = prefs.getValue("kaalAssist.provider", "gemini");
        for (int i = 0; i < IDS.length; i++) if (IDS[i].equals(selected)) providers.setSelectedIndex(i);
        models.setSelectedItem(prefs.getValue("kaalAssist.model." + provider(), ""));
        JPanel top = new JPanel(); top.setLayout(new BoxLayout(top, BoxLayout.Y_AXIS));
        JLabel title = new JLabel("Kaal Assist · Your keys, your models");
        title.setBorder(JBUI.Borders.emptyBottom(8)); top.add(title);
        top.add(row(providers, key, removeKey)); top.add(row(models, refresh)); top.add(row(mode, clear));
        add(top, BorderLayout.NORTH);
        transcript.setEditable(false); transcript.setLineWrap(true); transcript.setWrapStyleWord(true);
        transcript.setFont(new Font(Font.MONOSPACED, Font.PLAIN, 12));
        transcript.setText("Add a Gemini API key, or choose Ollama and refresh models.\n\nCloud requests use the selected provider's API balance. Local inference uses your computer.\n");
        add(new JScrollPane(transcript), BorderLayout.CENTER);
        JPanel bottom = new JPanel(); bottom.setLayout(new BoxLayout(bottom, BoxLayout.Y_AXIS));
        bottom.add(status); bottom.add(usage); prompt.setLineWrap(true); prompt.setWrapStyleWord(true);
        bottom.add(new JScrollPane(prompt)); bottom.add(includeContext); bottom.add(allowCommands);
        JButton settings = new JButton("Settings"); bottom.add(row(send, stop, settings)); stop.setEnabled(false);
        add(bottom, BorderLayout.SOUTH);
        providers.addActionListener(e -> {
            history.clear(); models.removeAllItems(); toolSupport.clear(); discoveredUrl = "";
            prefs.setValue("kaalAssist.provider", provider());
            models.setSelectedItem(prefs.getValue("kaalAssist.model." + provider(), ""));
            key.setEnabled(!provider().equals("ollama")); removeKey.setEnabled(!provider().equals("ollama"));
        });
        models.addActionListener(e -> {
            Object value = models.getSelectedItem();
            if (value != null) prefs.setValue("kaalAssist.model." + provider(), value.toString());
        });
        refresh.addActionListener(e -> refreshModels());
        key.addActionListener(e -> setKey()); removeKey.addActionListener(e -> deleteKey());
        send.addActionListener(e -> chat()); stop.addActionListener(e -> cancel());
        clear.addActionListener(e -> { history.clear(); transcript.setText(""); usage.setText(" "); });
        settings.addActionListener(e -> settings());
        prompt.getInputMap().put(KeyStroke.getKeyStroke("control ENTER"), "send");
        prompt.getInputMap().put(KeyStroke.getKeyStroke("meta ENTER"), "send");
        prompt.getActionMap().put("send", new AbstractAction() { @Override public void actionPerformed(ActionEvent e) { if (send.isEnabled()) chat(); }});
        key.setEnabled(!provider().equals("ollama")); removeKey.setEnabled(!provider().equals("ollama"));
    }

    private static JPanel row(Component... items) {
        JPanel panel = new JPanel(new FlowLayout(FlowLayout.LEFT, 4, 4));
        for (Component item : items) panel.add(item);
        return panel;
    }
    private String provider() { return IDS[providers.getSelectedIndex()]; }
    private static CredentialAttributes credential(String id) { return new CredentialAttributes("Kaal Assist API - " + id); }
    private void ui(Runnable r) { if (!disposed && !project.isDisposed()) ApplicationManager.getApplication().invokeLater(() -> { if (!disposed) r.run(); }); }
    private void append(String who, String text) { ui(() -> { transcript.append("\n" + who + "\n" + text + "\n"); transcript.setCaretPosition(transcript.getDocument().getLength()); }); }
    private void busy(boolean value, String text) {
        send.setEnabled(!value); providers.setEnabled(!value); refresh.setEnabled(!value); models.setEnabled(!value);
        key.setEnabled(!value && !provider().equals("ollama")); removeKey.setEnabled(key.isEnabled());
        clear.setEnabled(!value); mode.setEnabled(!value); stop.setEnabled(value); status.setText(text);
    }
    private static JsonObject object(Object... fields) {
        JsonObject out = new JsonObject();
        for (int i = 0; i < fields.length; i += 2) out.add((String) fields[i], JSON.toJsonTree(fields[i + 1]));
        return out;
    }
    private static String text(JsonObject obj, String field) { return obj.has(field) && !obj.get(field).isJsonNull() ? obj.get(field).getAsString() : ""; }

    private void setKey() {
        String id = provider();
        JPasswordField input = new JPasswordField(35);
        DialogWrapper dialog = new DialogWrapper(project) {
            { setTitle("Kaal Assist — Provider API Key"); setOKButtonText("Save key"); init(); }
            @Override protected @Nullable JComponent createCenterPanel() {
                JPanel p = new JPanel(new BorderLayout(0, 8));
                p.add(new JLabel("API key for " + id + " · stored in the IDE credential store"), BorderLayout.NORTH);
                p.add(input, BorderLayout.CENTER); return p;
            }
        };
        if (!dialog.showAndGet()) return;
        char[] chars = input.getPassword();
        String secret = new String(chars).trim(); Arrays.fill(chars, '\0'); input.setText("");
        if (secret.isEmpty()) { Messages.showErrorDialog(project, "The API key cannot be empty.", "Kaal Assist"); return; }
        worker.submit(() -> {
            try { PasswordSafe.getInstance().setPassword(credential(id), secret); ui(this::refreshModels); }
            catch (Exception e) { append("ERROR", "Could not save the API key in the IDE credential store."); }
        });
    }
    private void deleteKey() {
        String id = provider(); worker.submit(() -> {
            PasswordSafe.getInstance().setPassword(credential(id), null); append("SETTINGS", "Removed the saved " + id + " API key.");
        });
    }
    private void settings() {
        JTextField python = new JTextField(prefs.getValue("kaalAssist.python", ""), 35);
        JTextField endpoint = new JTextField(prefs.getValue("kaalAssist.ollamaUrl", ""), 35);
        JSpinner steps = new JSpinner(new SpinnerNumberModel(prefs.getInt("kaalAssist.maxSteps", 8), 1, 20, 1));
        DialogWrapper dialog = new DialogWrapper(project) {
            { setTitle("Kaal Assist Settings"); init(); }
            @Override protected @Nullable JComponent createCenterPanel() {
                JPanel p = new JPanel(new GridLayout(0, 1, 0, 5));
                p.add(new JLabel("Python 3.9+ executable (empty: automatic)")); p.add(python);
                p.add(new JLabel("Local Ollama URL (empty: automatic discovery)")); p.add(endpoint);
                p.add(new JLabel("Maximum provider requests per task")); p.add(steps); return p;
            }
        };
        if (dialog.showAndGet()) {
            prefs.setValue("kaalAssist.python", python.getText().trim());
            prefs.setValue("kaalAssist.ollamaUrl", endpoint.getText().trim());
            prefs.setValue("kaalAssist.maxSteps", ((Number) steps.getValue()).intValue(), 8); discoveredUrl = "";
        }
    }
    private void refreshModels() {
        String id = provider(); busy(true, "Discovering models…"); AtomicBoolean token = new AtomicBoolean(); cancelled = token;
        worker.submit(() -> {
            try {
                JsonObject request = object("op", "models", "provider", id, "api_key", id.equals("ollama") ? "" : PasswordSafe.getInstance().getPassword(credential(id)),
                        "base_url", prefs.getValue("kaalAssist.ollamaUrl", ""));
                backend(request, token, event -> {
                    if (text(event, "event").equals("models")) ui(() -> {
                        String previous = prefs.getValue("kaalAssist.model." + id, "");
                        models.removeAllItems(); toolSupport.clear();
                        for (JsonElement value : event.getAsJsonArray("models")) {
                            JsonObject model = value.getAsJsonObject(); String name = text(model, "id"); models.addItem(name);
                            if (model.has("tool_call") && !model.get("tool_call").isJsonNull()) toolSupport.put(name, model.get("tool_call").getAsBoolean());
                        }
                        if (!previous.isEmpty()) models.setSelectedItem(previous);
                        else for (int i = 0; i < models.getItemCount(); i++) if (models.getItemAt(i).equals("kaal-qwen2.5-coder:1.5b")) models.setSelectedIndex(i);
                        if (event.has("base_url")) discoveredUrl = text(event, "base_url");
                        status.setText("Models refreshed");
                    });
                    return false;
                });
            } catch (Exception e) { append("ERROR", e.getMessage()); }
            finally { ui(() -> busy(false, "Ready")); }
        });
    }

    private void chat() {
        String task = prompt.getText().trim(), id = provider();
        String model = String.valueOf(models.getEditor().getItem()).trim();
        if (task.isEmpty()) return;
        if (model.isEmpty()) { append("ERROR", "Refresh models or enter a model ID first."); return; }
        if (mode.getSelectedIndex() == 1 && Boolean.FALSE.equals(toolSupport.get(model))) { append("ERROR", "Choose Ask mode or a local model that supports tools."); return; }
        String root = project.getBasePath();
        if (root == null) { append("ERROR", "Open a project folder first."); return; }
        String context = "";
        if (includeContext.isSelected()) {
            Editor editor = FileEditorManager.getInstance(project).getSelectedTextEditor();
            if (editor != null) {
                VirtualFile file = FileDocumentManager.getInstance().getFile(editor.getDocument());
                if (file != null && Path.of(file.getPath()).normalize().startsWith(Path.of(root).normalize())) {
                    String content = editor.getSelectionModel().hasSelection() ? editor.getSelectionModel().getSelectedText() : editor.getDocument().getText();
                    if (content != null) context = file.getName() + "\n" + content.substring(0, Math.min(content.length(), 16000));
                }
            }
        }
        JsonObject request = object("op", "chat", "provider", id, "model", model, "workspace", root, "prompt", task,
                "context", context, "history", new ArrayList<>(history), "mode", mode.getSelectedIndex() == 1 ? "agent" : "ask",
                "allow_commands", allowCommands.isSelected(), "use_tools", !Boolean.FALSE.equals(toolSupport.get(model)),
                "base_url", discoveredUrl.isEmpty() ? prefs.getValue("kaalAssist.ollamaUrl", "") : discoveredUrl,
                "max_steps", prefs.getInt("kaalAssist.maxSteps", 8), "max_output_tokens", 4096);
        prompt.setText(""); append("YOU", task); busy(true, "Starting…");
        AtomicBoolean token = new AtomicBoolean(); cancelled = token;
        worker.submit(() -> {
            try {
                request.addProperty("api_key", id.equals("ollama") ? "" : PasswordSafe.getInstance().getPassword(credential(id)));
                backend(request, token, event -> {
                    String kind = text(event, "event");
                    if (kind.equals("assistant")) append("KAAL ASSIST", text(event, "text"));
                    else if (kind.equals("notice")) append("NOTICE", text(event, "text"));
                    else if (kind.equals("tool")) append("TOOL", text(event, "name") + " " + event.get("arguments"));
                    else if (kind.equals("tool_result") && event.get("result").isJsonObject() && event.getAsJsonObject("result").has("error")) append("NOTICE", text(event.getAsJsonObject("result"), "error"));
                    else if (kind.equals("usage")) ui(() -> usage.setText(text(event, "requests") + " request(s) · " + text(event, "input_tokens") + " input + " + text(event, "output_tokens") + " output tokens"));
                    else if (kind.equals("status")) ui(() -> status.setText("Working · step " + text(event, "step") + " / " + text(event, "max_steps")));
                    else if (kind.equals("done")) {
                        history.add(object("role", "user", "content", task)); history.add(object("role", "assistant", "content", text(event, "text")));
                        while (history.size() > 16) history.remove(0);
                    } else if (kind.equals("permission")) {
                        AtomicBoolean approved = new AtomicBoolean();
                        ApplicationManager.getApplication().invokeAndWait(() -> {
                            if (token.get() || disposed) return;
                            try {
                                if (text(event, "action").equals("write")) approved.set(review(root, event.getAsJsonObject("change")));
                                else if (text(event, "action").equals("command")) approved.set(Messages.showYesNoDialog(project,
                                        "Run in this project?\n" + event.get("argv"), "Kaal Assist — Command", "Run", "Reject", null) == Messages.YES);
                            } catch (Exception e) { Messages.showErrorDialog(project, e.getMessage(), "Kaal Assist"); }
                        });
                        return approved.get() && !token.get();
                    }
                    return false;
                });
            } catch (Exception e) { if (!token.get()) append("ERROR", e.getMessage()); }
            finally { request.remove("api_key"); ui(() -> busy(false, token.get() ? "Stopped" : "Ready")); }
        });
    }

    @FunctionalInterface private interface Events { boolean receive(JsonObject event) throws Exception; }
    private Path backendPath() throws IOException {
        Path folder = Path.of(PathManager.getSystemPath(), "kaal-assist", "0.1.0"); Files.createDirectories(folder);
        for (String name : new String[]{"bridge.py", "providers.py", "workspace.py"}) {
            try (InputStream input = AssistPanel.class.getResourceAsStream("/backend/" + name)) {
                if (input == null) throw new IOException("The plugin is missing its backend. Reinstall Kaal Assist.");
                Files.copy(input, folder.resolve(name), StandardCopyOption.REPLACE_EXISTING);
            }
        }
        return folder.resolve("bridge.py");
    }
    private void backend(JsonObject request, AtomicBoolean token, Events events) throws Exception {
        String python = prefs.getValue("kaalAssist.python", "");
        boolean windows = System.getProperty("os.name").toLowerCase(Locale.ROOT).contains("win");
        List<String> command = new ArrayList<>(); command.add(python.isEmpty() ? windows ? "py" : "python3" : python);
        if (python.isEmpty() && windows) command.add("-3"); command.add("-u"); command.add(backendPath().toString());
        Process process;
        try { process = new ProcessBuilder(command).start(); }
        catch (IOException e) { throw new IOException("Could not start Python 3.9+. Set its executable in Kaal Assist Settings."); }
        active = process;
        if (token.get()) process.destroyForcibly();
        Thread errors = new Thread(() -> { try { process.getErrorStream().transferTo(OutputStream.nullOutputStream()); } catch (IOException ignored) {} }, "Kaal Assist stderr");
        errors.setDaemon(true); errors.start(); boolean complete = false;
        try (BufferedWriter writer = new BufferedWriter(new OutputStreamWriter(process.getOutputStream(), StandardCharsets.UTF_8));
             BufferedReader reader = new BufferedReader(new InputStreamReader(process.getInputStream(), StandardCharsets.UTF_8))) {
            writer.write(JSON.toJson(request)); writer.newLine(); writer.flush();
            String line;
            while (!token.get() && (line = reader.readLine()) != null) {
                JsonObject event = JsonParser.parseString(line).getAsJsonObject(); String kind = text(event, "event");
                if (kind.equals("error")) throw new IOException(text(event, "text"));
                if (kind.equals("done") || kind.equals("models")) complete = true;
                boolean approved = events.receive(event);
                if (kind.equals("permission")) { writer.write(JSON.toJson(object("id", text(event, "id"), "approved", approved))); writer.newLine(); writer.flush(); }
            }
            if (!complete && !token.get()) throw new IOException("The assistant stopped before returning a response.");
        } finally { process.destroy(); if (active == process) active = null; }
    }
    private static Path safePath(String rootText, String relative) throws IOException {
        Path root = Path.of(rootText).toRealPath(), rel = Path.of(relative);
        if (rel.isAbsolute() || relative.isBlank()) throw new IOException("Expected a relative project file path.");
        for (Path piece : rel) if (piece.toString().equals("..")) throw new IOException("The path leaves the project.");
        Path target = root.resolve(rel).normalize(), ancestor = target;
        while (!Files.exists(ancestor, LinkOption.NOFOLLOW_LINKS)) ancestor = ancestor.getParent();
        if (!target.startsWith(root) || target.equals(root) || !ancestor.toRealPath().startsWith(root)) throw new IOException("The file resolves outside the project.");
        return target;
    }
    private static boolean unchanged(Path target, JsonObject change) throws Exception {
        boolean existed = change.get("existed").getAsBoolean();
        if (!Files.exists(target)) return !existed;
        return existed && HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(Files.readAllBytes(target))).equals(text(change, "before_sha256"));
    }
    private void checkDirty(Path target) throws IOException {
        VirtualFile file = LocalFileSystem.getInstance().refreshAndFindFileByNioFile(target);
        if (file != null) {
            Document document = FileDocumentManager.getInstance().getCachedDocument(file);
            if (document != null && FileDocumentManager.getInstance().isDocumentUnsaved(document)) throw new IOException("Save or discard your unsaved edits before applying an AI change to " + target.getFileName());
        }
    }
    private boolean review(String root, JsonObject change) throws Exception {
        Path target = safePath(root, text(change, "path")); checkDirty(target);
        if (!unchanged(target, change)) throw new IOException("This file changed since it was read. No changes applied.");
        DialogWrapper dialog = new DialogWrapper(project) {
            { setTitle("Kaal Assist — " + text(change, "path")); setOKButtonText("Apply change"); setCancelButtonText("Reject"); init(); }
            @Override protected @Nullable JComponent createCenterPanel() {
                DiffContentFactory factory = DiffContentFactory.getInstance();
                DiffRequestPanel panel = DiffManager.getInstance().createRequestPanel(project, getDisposable(), null);
                panel.setRequest(new SimpleDiffRequest(text(change, "path"),
                        factory.create(project, text(change, "before"), FileTypeManager.getInstance().getFileTypeByFileName(target.getFileName().toString())),
                        factory.create(project, text(change, "content"), FileTypeManager.getInstance().getFileTypeByFileName(target.getFileName().toString())), "Current file", "Proposed change"));
                panel.getComponent().setPreferredSize(new Dimension(880, 580)); return panel.getComponent();
            }
        };
        if (!dialog.showAndGet() || cancelled.get()) return false;
        safePath(root, text(change, "path")); checkDirty(target);
        if (!unchanged(target, change)) throw new IOException("The file changed during review. No changes applied.");
        AtomicReference<Exception> failure = new AtomicReference<>();
        WriteCommandAction.runWriteCommandAction(project, () -> {
            try {
                VirtualFile file = LocalFileSystem.getInstance().refreshAndFindFileByNioFile(target);
                if (file == null) {
                    VirtualFile parent = VfsUtil.createDirectoryIfMissing(target.getParent().toString());
                    if (parent == null) throw new IOException("Could not create the target directory.");
                    file = parent.createChildData(this, target.getFileName().toString());
                }
                Document doc = FileDocumentManager.getInstance().getDocument(file);
                if (doc == null) throw new IOException("The IDE cannot edit this file as text.");
                doc.setText(text(change, "content")); FileDocumentManager.getInstance().saveDocument(doc);
            } catch (Exception e) { failure.set(e); }
        });
        if (failure.get() != null) throw failure.get();
        return true;
    }
    private void cancel() {
        cancelled.set(true);
        Process process = active;
        if (process != null) { process.descendants().forEach(ProcessHandle::destroyForcibly); process.destroyForcibly(); }
        status.setText("Stopping…");
    }
    @Override public void dispose() { disposed = true; cancel(); worker.shutdownNow(); }
}
