/* Dockable tool views share the engine and its selection. MIT License.
 * Copyright (c) 2026 Clifford Swartz. */
import * as vscode from "vscode";

export type Surface = "canvas" | "inspector" | "console" | "timeline";
const ids = {
    inspector: "peripheralPretender.inspector",
    console: "peripheralPretender.console",
    timeline: "peripheralPretender.timeline",
};
interface Hooks {
    port(): number | undefined;
    html(port: number, surface: Surface): Promise<string>;
    open(): Promise<boolean>;
    changed: vscode.Event<void>;
}
type WireState = { start: string | null; connection: string | null };

export class DockViews implements vscode.Disposable {
    private views = new Map<string, vscode.WebviewView>();
    private ports = new Map<string, number | undefined>();
    private canvas?: vscode.Webview;
    private wire: WireState = { start: null, connection: null };
    private disposables: vscode.Disposable[] = [];

    constructor(private hooks: Hooks) {
        for (const surface of ["inspector", "console", "timeline"] as const) {
            this.disposables.push(vscode.window.registerWebviewViewProvider(ids[surface], {
                resolveWebviewView: view => {
                    this.views.set(surface, view);
                    this.disposables.push(view.onDidDispose(() => {
                        this.views.delete(surface); this.ports.delete(surface);
                    }), view.onDidChangeVisibility(() => {
                        if (view.visible) void this.render(surface, view);
                    }), view.webview.onDidReceiveMessage(message => this.message(message, view.webview)));
                    return this.render(surface, view);
                },
            }));
        }
        this.disposables.push(hooks.changed(() => {
            for (const [surface, view] of this.views) void this.render(surface as keyof typeof ids, view);
        }));
    }
    attachCanvas(webview: vscode.Webview): vscode.Disposable {
        this.canvas = webview;
        const listener = webview.onDidReceiveMessage(message => this.message(message, webview));
        return {dispose:()=>{listener.dispose(); if(this.canvas===webview)this.canvas=undefined;}};
    }
    async reveal(surface: keyof typeof ids): Promise<void> {
        await vscode.commands.executeCommand(`${ids[surface]}.focus`);
    }
    private async render(surface: keyof typeof ids, view: vscode.WebviewView): Promise<void> {
        const port = this.hooks.port();
        if (this.ports.has(surface) && this.ports.get(surface) === port) return;
        this.ports.set(surface, port);
        view.webview.options = { enableScripts: true,
            portMapping: port ? [{ webviewPort: port, extensionHostPort: port }] : [] };
        if (!port) {
            view.webview.html = `<!doctype html><html><body style="font:var(--vscode-font-size) var(--vscode-font-family);color:var(--vscode-foreground);padding:12px">
                <p>Open an electronics workspace to use this view.</p><button id="open">Open workspace</button>
                <script>const host=acquireVsCodeApi();document.getElementById('open').onclick=()=>host.postMessage({type:'open-workspace'});</script></body></html>`;
            return;
        }
        try {
            const html = await this.hooks.html(port, surface);
            if (this.hooks.port() === port && this.views.get(surface) === view) view.webview.html = html;
        } catch {
            this.ports.delete(surface); // retry when reopened or the engine changes
        }
    }
    private async message(message: unknown, sender: vscode.Webview): Promise<void> {
        if (!message || typeof message !== "object") return;
        const m = message as Record<string, unknown>;
        if (m.type === "engine-request" && typeof m.id === "string" && m.id.length < 100) {
            const req = m.request as Record<string, unknown> | undefined;
            const port = this.hooks.port();
            let error: string | undefined;
            try {
                if (!port) throw new Error("Simulator disconnected. Reopen the workspace.");
                if (!req || !["circuit-edit", "pcb-edit", "firmware-control"].includes(String(req.type)))
                    throw new Error("Unsupported tool request");
                const body = JSON.stringify(req);
                if (body.length > 65536) throw new Error("Tool request is too large");
                const response = await fetch(`http://127.0.0.1:${port}/api/request`, {
                    method: "POST", headers: {"Content-Type":"application/json"}, body,
                    signal: AbortSignal.timeout(15000),
                });
                if (!response.ok) throw new Error(await response.text());
            } catch (e) { error = (e as Error).message; }
            await sender.postMessage({type:"engine-response", id:m.id, error});
            return;
        }
        if (m.type === "open-workspace") { await this.hooks.open(); return; }
        if (m.type === "show-tool" && typeof m.surface === "string" && Object.hasOwn(ids, m.surface)) {
            await this.reveal(m.surface as keyof typeof ids); return;
        }
        if (m.type === "close-tool") { await vscode.commands.executeCommand("workbench.action.closePanel"); return; }
        if (m.type === "tools-ready") { await sender.postMessage({type:"wire-state", ...this.wire}); return; }
        const uuid = (v: unknown): v is string => typeof v === "string" && /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(v);
        if (m.type === "wire-state" && (m.start === null || uuid(m.start)) &&
            (m.connection === null || uuid(m.connection))) {
            this.wire = {start:m.start, connection:m.connection};
            this.broadcast({type:"wire-state", ...this.wire}, sender);
        } else if (m.type === "expand-symbol" && uuid(m.component) && typeof m.expanded === "boolean") {
            this.broadcast({type:m.type, component:m.component, expanded:m.expanded}, sender);
        }
    }
    private broadcast(message: object, sender: vscode.Webview): void {
        const recipients = [this.canvas, ...Array.from(this.views.values(), v => v.webview)];
        for (const recipient of recipients) if (recipient && recipient !== sender) void recipient.postMessage(message);
    }
    dispose(): void { for (const item of this.disposables) item.dispose(); }
}
