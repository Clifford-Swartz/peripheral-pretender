/*
 * Peripheral Pretender for VS Code: the twin's board view in a panel.
 *
 * The extension is a thin shell. The engine (tools/pp_web, Python, with
 * the pp-qemu binaries) runs as a child process on a free loopback port,
 * and the panel shows its page: the workspace, with the board, Click
 * boards, parts and firmware it had last time (or an empty bench with
 * templates). Picking a board switches the running engine to it. The
 * platform VSIX bundles a slim engine (engine/python, engine/app, and the
 * packs it carries in engine/app/packs: scripts/build_vsix.py), so installing
 * the extension is all a user does, and the rest comes when it is needed
 * (tools/store.py). For development, peripheralPretender.engineRoot runs a
 * checkout with a system Python.
 *
 * Copyright (c) 2026 Clifford Swartz.
 */

import * as cp from "child_process";
import * as fs from "fs";
import * as http from "http";
import * as net from "net";
import * as os from "os";
import * as path from "path";
import * as vscode from "vscode";
import { AgentChat } from "./chat";
import { hardwareHost } from "./hardware";
import {registerTargetBreakpointView} from './agent/debugger';
import { registerLauncher } from "./launcher";
import { boardArch, elfArch, registerDebug } from "./debug";
import { DockViews, Surface, DesignView } from "./docks";
import {EngineProcess,observeEngineExit,stopEngineProcess} from './engine-lifecycle';

interface Engine extends EngineProcess {
    proc?: cp.ChildProcess;     /* none: an engine already running, adopted */
    port: number;
    board?: string;             /* as the engine last said (/api/state) */
    name?: string;
    poll?: NodeJS.Timeout;
}

export interface Board {
    id: string;
    name: string;
    machine: string;            /* QEMU machine: says Arm or AVR */
}

let engine: Engine | undefined;
let starting: Promise<boolean> | undefined;   /* an engine on its way */
const panels = new Map<DesignView, vscode.WebviewPanel>();
const panelPorts = new Map<DesignView, number>();
const viewTitles: Record<DesignView, string> = {circuit:"Circuit", pcb:"PCB", simulation:"Simulation"};
let log: vscode.LogOutputChannel;     /* also saved under the exthost logs */
let status: vscode.StatusBarItem;
let docks: DockViews;
let chat: AgentChat;

/* Where the engine lives and how to start it */
interface Layout {
    python: string;
    root: string;               /* the project root: tools/, devices/ */
    env: NodeJS.ProcessEnv;
}

function layout(ctx: vscode.ExtensionContext): Layout {
    const cfg = vscode.workspace.getConfiguration("peripheralPretender");
    const env: NodeJS.ProcessEnv = { ...process.env };
    const packIndex = cfg.get<string>("packIndex", "").trim();
    if (packIndex) { env.PP_PACK_INDEX = packIndex; }
    const dev = cfg.get<string>("engineRoot", "");

    env.PP_WEB_BENCH_DIR = path.join(ctx.globalStorageUri.fsPath, "bench");
    env.PYTHONUNBUFFERED = "1";
    if (dev) {
        const py = cfg.get<string>("python", "") ||
            (process.platform === "win32" ? "py" : "python3");
        return { python: py, root: dev, env };
    }
    const base = path.join(ctx.extensionPath, "engine");

    env.PYTHONNOUSERSITE = "1";
    return {
        python: path.join(base, "python",
                          process.platform === "win32" ? "python.exe"
                                                       : "bin/python3"),
        root: path.join(base, "app"),
        env,
    };
}

function versionKey(version: string): number[] {
    return version.split(".").map((n) => parseInt(n, 10) || 0);
}

function newerFirst(a: string, b: string): number {
    const x = versionKey(a), y = versionKey(b);
    for (let i = 0; i < 3; i++) {
        if ((x[i] || 0) !== (y[i] || 0)) {
            return (y[i] || 0) - (x[i] || 0);
        }
    }
    return 0;
}

/*
 * Where the engine's files may be, in order: its root, then each installed
 * pack, newest version (as tools/store.py reads them).
 */
function packRoots(root: string): string[] {
    const home = process.env.PP_PACKS ||
        path.join(os.homedir(), ".pp", "packs");
    const seen = new Set<string>();
    const out = [root];

    for (const base of [home, path.join(root, "packs")]) {
        if (!fs.existsSync(base)) {
            continue;
        }
        for (const id of fs.readdirSync(base)) {
            const dir = path.join(base, id);
            if (seen.has(id) || !fs.statSync(dir).isDirectory()) {
                continue;
            }
            const version = fs.readdirSync(dir)
                .filter((v) => !v.startsWith(".") &&
                        fs.existsSync(path.join(dir, v, "pack.json")))
                .sort(newerFirst)[0];
            if (version) {
                seen.add(id);
                out.push(path.join(dir, version));
            }
        }
    }
    return out;
}

function findFile(root: string, rel: string): string | undefined {
    return packRoots(root).map((r) => path.join(r, rel))
        .find((p) => fs.existsSync(p));
}

/* gdb-multiarch (Arm and AVR): configured, or the debug pack's */
function gdbPath(ctx: vscode.ExtensionContext): string | undefined {
    const cfg = vscode.workspace.getConfiguration("peripheralPretender");
    const exe = process.platform === "win32" ? ".exe" : "";
    const set = cfg.get<string>("gdbPath", "");

    if (set) {
        return set;
    }
    return findFile(layout(ctx).root, `gdb/bin/gdb-multiarch${exe}`) ||
        (cfg.get<string>("engineRoot", "") ?
            (process.platform === "win32" ?
                "C:/msys64/ucrt64/bin/gdb-multiarch.exe" : "gdb-multiarch") :
            undefined);
}

/* Run the engine's pack manager; what it printed, or throws what it said */
function packs(ctx: vscode.ExtensionContext, args: string[]): Promise<string> {
    const lay = layout(ctx);

    return new Promise((resolve, reject) => {
        cp.execFile(lay.python, ["-m", "tools.pp", "packs", ...args],
                    { cwd: lay.root, env: lay.env, windowsHide: true,
                      maxBuffer: 1 << 24 },
                    (err, stdout, stderr) => {
            if (err) {
                reject(new Error(stderr.trim() || err.message));
            } else {
                resolve(stdout);
            }
        });
    });
}

/* Install packs, with a notification while it runs; whether it worked */
async function installPacks(ctx: vscode.ExtensionContext, ids: string[],
                            title: string): Promise<boolean> {
    try {
        await vscode.window.withProgress(
            { location: vscode.ProgressLocation.Notification,
              title: `Installing ${title}` },
            () => packs(ctx, ["install", ...ids]));
    } catch (err) {
        vscode.window.showErrorMessage(
            `Twin: could not install ${title}: ${(err as Error).message}`);
        return false;
    }
    mcpChanged.fire();
    if (engine) {
        await requestEngine(engine.port, { type: "packs-changed" });
    }
    return true;
}

/* gdb, offering the debug pack the first time it is needed */
async function gdbOrInstall(ctx: vscode.ExtensionContext):
        Promise<string | undefined> {
    const found = gdbPath(ctx);
    if (found) {
        return found;
    }
    const pick = await vscode.window.showInformationMessage(
        "Debugging on the twin needs the debugger pack, which is a separate " +
        "download.", "Install");
    if (pick !== "Install" ||
            !await installPacks(ctx, ["debug"], "the debugger")) {
        return undefined;
    }
    return gdbPath(ctx);
}

/* Pick something not installed and install it */
async function installPack(ctx: vscode.ExtensionContext): Promise<void> {
    let rows: { id: string; kind: string; title: string;
                installed: string | null; download: number | null }[];
    try {
        rows = JSON.parse(await packs(ctx, ["list", "--json"]));
    } catch (err) {
        vscode.window.showErrorMessage(
            `Twin: no pack list: ${(err as Error).message}`);
        return;
    }
    const items = rows.filter((r) => !r.installed && r.kind !== "family")
        .map((r) => ({
            label: r.title || r.id,
            description: `${r.kind}, ${((r.download || 0) / 1e6).toFixed(1)} MB`,
            id: r.id,
        }));
    if (!items.length) {
        vscode.window.showInformationMessage(
            "Twin: nothing more to install (or no network).");
        return;
    }
    const pick = await vscode.window.showQuickPick(items, {
        placeHolder: "Install a board, Click group or add-on" });
    if (pick) {
        await installPacks(ctx, [pick.id], pick.label);
    }
}

function requestEngine(port: number, body: object): Promise<void> {
    return new Promise((resolve) => {
        const req = http.request({ host: "127.0.0.1", port, method: "POST",
                                   path: "/api/request",
                                   headers: { "Content-Type":
                                              "application/json" } },
                                 (res) => { res.resume(); resolve(); });
        req.on("error", () => resolve());
        req.end(JSON.stringify(body));
    });
}

function boards(root: string): Board[] {
    const found = new Map<string, Board>();

    for (const base of packRoots(root)) {
        const dir = path.join(base, "tools", "pp_web", "boards");
        for (const id of fs.existsSync(dir) ? fs.readdirSync(dir) : []) {
            const file = path.join(dir, id, "board.json");
            if (found.has(id) || !fs.existsSync(file)) {
                continue;
            }
            try {
                const doc = JSON.parse(fs.readFileSync(file, "utf8"));
                found.set(id, { id: doc.id || id, name: doc.name || id,
                                machine: doc.machine || "" });
            } catch {
                /* not a board */
            }
        }
    }
    return [...found.values()].sort((a, b) => a.name.localeCompare(b.name));
}

function freePort(): Promise<number> {
    return new Promise((resolve, reject) => {
        const srv = net.createServer();
        srv.once("error", reject);
        srv.listen(0, "127.0.0.1", () => {
            const port = (srv.address() as net.AddressInfo).port;
            srv.close(() => resolve(port));
        });
    });
}

/* Resolves once the engine answers HTTP, rejects if it exits first */
async function waitReady(e: Engine, timeoutMs: number): Promise<void> {
    const deadline = Date.now() + timeoutMs;

    while (Date.now() < deadline) {
        if (e.closed || e.proc && (e.proc.exitCode !== null || e.proc.signalCode !== null)) {
            throw new Error(`engine exited (${e.proc?.exitCode ?? e.proc?.signalCode ?? 'closed'})`);
        }
        try {
            const r = await fetch(`http://127.0.0.1:${e.port}/`,{signal:AbortSignal.timeout(2000)});
            if (r.ok) {
                return;
            }
        } catch {
            /* not listening yet */
        }
        await new Promise((r) => setTimeout(r, 200));
    }
    throw new Error("engine did not start in time");
}

async function pickBoard(root: string, ask = false,
                         only?: (b: Board) => boolean)
                         : Promise<string | undefined> {
    const cfg = vscode.workspace.getConfiguration("peripheralPretender");
    const fixed = cfg.get<string>("board", "");
    const all = boards(root).filter(only || (() => true));

    if (fixed && !ask && all.some((b) => b.id === fixed)) {
        return fixed;
    }
    if (all.length === 1 && only) {
        return all[0].id;
    }
    const items = all.map((b) => ({ label: b.name, id: b.id }));
    if (!items.length) {
        vscode.window.showErrorMessage(
            `Peripheral Pretender: no boards found under ${root}`);
        return undefined;
    }
    const pick = await vscode.window.showQuickPick(items, {
        placeHolder: "Board to run the twin of",
    });
    return pick?.id;
}

function stopEngine(): void {
    if (engine) {
        const e = engine;
        engine = undefined;
        stopEngineProcess(e); // Adopted engines have no owned process handle.
    }
    refresh();
}

/*
 * An engine already running on this workspace (the MCP server starts one
 * when an assistant uses the bench first): each engine says where it
 * listens in ~/.pp_web/engines
 */
async function runningEngine(lay: Layout): Promise<Engine | undefined> {
    const dir = path.join(os.homedir(), ".pp_web", "engines");
    const mine = path.resolve(lay.env.PP_WEB_BENCH_DIR as string,
                              "workspace.json").toLowerCase();

    for (const f of fs.existsSync(dir) ? fs.readdirSync(dir) : []) {
        try {
            const info = JSON.parse(fs.readFileSync(path.join(dir, f), "utf8"));
            if (path.resolve(info.workspace).toLowerCase() !== mine) {
                continue;
            }
            const r = await fetch(`http://127.0.0.1:${info.port}/api/state`,{signal:AbortSignal.timeout(3000)});
            if (r.ok) {
                const page = await fetch(`http://127.0.0.1:${info.port}/`, {signal:AbortSignal.timeout(3000)});
                if (page.ok && supportsWindows(await page.text())) return { port: info.port };
                log.info(`Skipping older engine on port ${info.port}; dockable windows require a newer frontend.`);
            }
        } catch {
            /* gone, or not an engine file */
        }
    }
    return undefined;
}

/* Engine started or stopped: the status bar and docked views follow */
const changed = new vscode.EventEmitter<void>();

function refresh(): void {
    if (engine) {
        const name = engine.name?.replace(/\s*\(.*$/, "") || "empty bench";
        status.text = `$(circuit-board) Twin: ${name}`;
        status.tooltip = `Peripheral Pretender: ${engine.name || "no board"} ` +
            `on port ${engine.port}. Click to show the bench.`;
        status.command = "peripheralPretender.open";
    } else {
        status.text = "$(circuit-board) Twin";
        status.tooltip = "Peripheral Pretender: open a board";
        status.command = "peripheralPretender.open";
    }
    status.show();
    changed.fire();
}

/* Which board the engine has, for the status bar and docked views */
async function poll(e: Engine): Promise<void> {
    try {
        const r = await fetch(`http://127.0.0.1:${e.port}/api/state`,{signal:AbortSignal.timeout(3000)});
        const s = await r.json() as { board: string | null; name: string | null;process_guard?:{active:boolean;owner_pid:number} };
        if(e.closed)return;
        e.guarded=!!s.process_guard?.active&&s.process_guard.owner_pid===e.proc?.pid;
        if (s.board !== (e.board ?? null) || s.name !== (e.name ?? null)) {
            e.board = s.board ?? undefined;
            e.name = s.name ?? undefined;
            for (const [view, panel] of panels) panel.title = `${viewTitles[view]} · ${e.name?.replace(/\s*\(.*$/, "") || "workspace"}`;
            refresh();
        }
    } catch {
        /* restarting */
    }
}

/* The engine on the last workspace, or on @board when given */
async function startEngine(ctx: vscode.ExtensionContext,
                           board?: string): Promise<Engine> {
    const lay = layout(ctx);
    const cfg = vscode.workspace.getConfiguration("peripheralPretender");
    const port = await freePort();
    const args = ["-m", "tools.pp_web", "--port", String(port),
                  ...(board ? ["--board", board] : [])];
    const folder = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;

    if (folder && cfg.get<boolean>("watch", true)) {
        args.push("--watch", folder);
    }
    if (!fs.existsSync(lay.root)) {
        throw new Error(`no engine at ${lay.root}`);
    }
    const running = await runningEngine(lay);
    if (running) {
        log.appendLine(`[twin] the engine on port ${running.port} runs this ` +
                       "workspace already: showing it");
        await poll(running);
        running.poll = setInterval(() => poll(running), 2000);
        return running;
    }
    fs.mkdirSync(lay.env.PP_WEB_BENCH_DIR as string, { recursive: true });
    log.appendLine(`[twin] ${lay.python} ${args.join(" ")} (in ${lay.root})`);
    const proc = cp.spawn(lay.python, args, {
        cwd: lay.root, env: lay.env, windowsHide: true,
    });
    proc.stdout?.on("data", (d) => log.append(d.toString()));
    proc.stderr?.on("data", (d) => log.append(d.toString()));
    proc.on("error", (err) => log.appendLine(`[twin] ${err.message}`));
    const e: Engine = { proc, port };
    observeEngineExit(e, (code) => {
        log.appendLine(`[twin] engine exited (${code})`);
        if (engine === e) {
            engine = undefined;
            refresh();
        }
    });
    try{
        await waitReady(e, 30000);
        await poll(e);
        if(e.closed)throw Error('Engine exited during startup');
        e.poll = setInterval(() => poll(e), 2000);
        return e;
    }catch(error){stopEngineProcess(e);throw error;}
}

/* Switch the running engine to @board */
async function switchTo(e: Engine, board: string): Promise<void> {
    const r = await fetch(`http://127.0.0.1:${e.port}/api/board`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ board }),
    });
    if (!r.ok) {
        throw new Error(await r.text());
    }
    await poll(e);
}

/*
 * The engine's page itself, loaded straight into the webview with <base>
 * pointing at the engine. Not in an iframe: native dropdowns, keyboard
 * focus and drag and drop misbehave in an iframe nested in a webview.
 */
export function supportsWindows(html: string): boolean {
    return /<meta\s+name="pp-window-api"\s+content="3"\s*\/?\s*>/i.test(html);
}

export function injectPage(html: string, port: number, surface: Surface = "canvas"): string {
    const engine = `http://127.0.0.1:${port}`;
    const head = `<base href="${engine}/">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; ` +
        `script-src ${engine} 'unsafe-inline'; style-src ${engine} 'unsafe-inline'; ` +
        `img-src ${engine} data: blob:; font-src ${engine} data:; ` +
        `media-src ${engine} blob:; ` +
        `connect-src ${engine} ws://127.0.0.1:${port};">`;

    return html.replace(/<head>/i, `<head>\n${head}`)
        .replace(/<body>/i, `<body data-host="vscode" data-surface="${surface}">`);
}

async function pageHtml(port: number, surface: Surface = "canvas"): Promise<string> {
    const r = await fetch(`http://127.0.0.1:${port}/`);
    const html = await r.text();
    if (!r.ok || !supportsWindows(html)) throw new Error("The simulator engine is older than this extension. Update engineRoot or reopen with the bundled engine.");
    return injectPage(html, port, surface);
}

function trackPanel(view: DesignView, panel: vscode.WebviewPanel): void {
    const bridge = docks.attachCanvas(panel.webview);
    panels.set(view, panel);
    panel.onDidDispose(() => {
        bridge.dispose();
        if (panels.get(view) === panel) { panels.delete(view); panelPorts.delete(view); }
    });
}

async function showPanel(port: number, board?: string, view: DesignView = "simulation",
                         column: vscode.ViewColumn = vscode.ViewColumn.Active): Promise<void> {
    let panel = panels.get(view);
    if (!panel) {
        panel = vscode.window.createWebviewPanel(
            "peripheralPretender." + view, view, column, {
                enableScripts: true,
                retainContextWhenHidden: true,
                portMapping: [{ webviewPort: port, extensionHostPort: port }],
            });
        trackPanel(view, panel);
    }
    panel.title = `${viewTitles[view]} · ${board?.replace(/\s*\(.*$/, "") || "workspace"}`;
    if (panelPorts.get(view) !== port) {
        panelPorts.set(view, port);
        panel.webview.html = await pageHtml(port, view);
    }
    panel.reveal();
}

async function openDesign(ctx: vscode.ExtensionContext, view: DesignView | "code" | "chat",
                          beside = false, sender?: vscode.Webview): Promise<void> {
    const source = [...panels.values()].find(p => p.webview === sender);
    if (source) source.reveal(source.viewColumn);
    if (view === "chat") { chat.show(beside); return; }
    if (view === "code") {
        const files = await vscode.workspace.findFiles("**/*.{c,h,cpp,hpp,S,s,ld,py}", "**/{node_modules,.git,build,out,dist}/**", 300);
        const selected = files.length ? await vscode.window.showQuickPick(files.map(uri => ({
            label: vscode.workspace.asRelativePath(uri), uri })), {placeHolder:"Open project source or header"}) : undefined;
        const uri = selected?.uri || (!files.length ? (await vscode.window.showOpenDialog({canSelectMany:false,
            filters:{"Source and headers":["c","h","cpp","hpp","S","s","ld","py"]}}))?.[0] : undefined);
        if (uri) await vscode.window.showTextDocument(uri, {viewColumn:beside?vscode.ViewColumn.Beside:vscode.ViewColumn.Active, preview:false});
        return;
    }
    if (!engine && !(await open(ctx, undefined, view))) return;
    if (engine) await showPanel(engine.port, engine.name, view,
                               beside?vscode.ViewColumn.Beside:vscode.ViewColumn.Active);
}

/*
 * Show the bench: the running engine (switched to @choice, if given), or
 * a new one on the last workspace (the "board" setting, or @choice, picks
 * a board instead)
 */
async function open(ctx: vscode.ExtensionContext,
                    choice?: string, view: DesignView = "simulation"): Promise<boolean> {
    if (starting) {
        /* Multiple views and commands can ask at once: one engine */
        await starting;
    }
    if (engine) {
        if (choice && choice !== engine.board) {
            try {
                await switchTo(engine, choice);
            } catch (err) {
                vscode.window.showErrorMessage(
                    `Peripheral Pretender: ${(err as Error).message}`);
                return false;
            }
        }
        await showPanel(engine.port, engine.name, view);
        return true;
    }
    const cfg = vscode.workspace.getConfiguration("peripheralPretender");
    const board = choice || cfg.get<string>("board", "") || undefined;
    starting = launch(ctx, board, view);
    try {
        return await starting;
    } finally {
        starting = undefined;
    }
}

async function launch(ctx: vscode.ExtensionContext,
                      board?: string, view: DesignView = "simulation"): Promise<boolean> {
    try {
        engine = await vscode.window.withProgress({
            location: vscode.ProgressLocation.Notification,
            title: "Starting the twin",
        }, () => startEngine(ctx, board));
    } catch (err) {
        stopEngine();
        log.show(true);
        vscode.window.showErrorMessage(
            `Peripheral Pretender: ${(err as Error).message}`);
        return false;
    }
    refresh();
    await showPanel(engine.port, engine.name, view);
    return true;
}

async function runElf(ctx: vscode.ExtensionContext,
                      uri?: vscode.Uri): Promise<void> {
    if (!uri) {
        const picked = await vscode.window.showOpenDialog({
            filters: { "ELF": ["elf"] }, canSelectMany: false,
        });
        uri = picked?.[0];
    }
    if (!uri || !(await open(ctx)) || !engine) {
        return;
    }
    /* An empty bench, or a board of another architecture: pick one */
    const arch = elfArch(uri.fsPath);
    const here = boards(layout(ctx).root).find((b) => b.id === engine?.board);
    if (!here || (arch && boardArch(here) !== arch)) {
        const board = await pickBoard(layout(ctx).root, true,
                                      (b) => !arch || boardArch(b) === arch);
        if (!board || !(await open(ctx, board)) || !engine) {
            return;
        }
    }
    const data = await vscode.workspace.fs.readFile(uri);
    const name = encodeURIComponent(path.basename(uri.fsPath));
    const r = await fetch(`http://127.0.0.1:${engine.port}/api/firmware?name=${name}`, {
        method: "POST", body: data,
    });
    if (!r.ok) {
        vscode.window.showErrorMessage(
            `Peripheral Pretender: ${await r.text()}`);
    }
}

/* For tests and other extensions: the running engine's port, if any */
export interface Api {
    port(): number | undefined;
}

export function activate(ctx: vscode.ExtensionContext): Api {
    registerTargetBreakpointView(ctx);
    ctx.subscriptions.push(hardwareHost());
    log = vscode.window.createOutputChannel("Peripheral Pretender",
                                            { log: true });
    status = vscode.window.createStatusBarItem(
        vscode.StatusBarAlignment.Left, 50);
    chat = new AgentChat(ctx, {
        port:()=>engine?.port, open:()=>open(ctx), log:m=>log.info(m),
        openView:(view,beside)=>openDesign(ctx,view as DesignView | "code" | "chat",beside),
        server:async port=>{
            const lay=layout(ctx), env:Record<string,string>={};
            if(!findFile(lay.root,"tools/pp_mcp/__main__.py") &&
               !(await installPacks(ctx,["assistant"],"AI Assistant tools")))
                throw new Error("AI Assistant needs its assistant pack. Install it from a configured pack index or import an offline bundle.");
            for(const [k,v] of Object.entries(lay.env)) if(typeof v==='string')env[k]=v;
            env.PP_BENCH_URL=`http://127.0.0.1:${port}`;
            return {command:lay.python,args:["-c","import sys,runpy;sys.path.insert(0,"+JSON.stringify(lay.root)+");runpy.run_module('tools.pp_mcp',run_name='__main__')"],env};
        },
    });
    docks = new DockViews({port:()=>engine?.port, html:pageHtml,
        open:()=>open(ctx), changed:changed.event,
        openDesign:(view,beside,sender)=>openDesign(ctx,view,beside,sender)});
    ctx.subscriptions.push(
        log, status, docks, chat,
        vscode.commands.registerCommand("peripheralPretender.configureAgent",()=>chat.configure()),
        vscode.window.registerWebviewPanelSerializer("peripheralPretender.chat",{
            async deserializeWebviewPanel(panel){chat.show(false,panel);}
        }),
        ...(["circuit", "pcb", "simulation", "code", "chat"] as const).map(view =>
            vscode.commands.registerCommand("peripheralPretender.open" + view[0].toUpperCase()+view.slice(1),
                (uri?: vscode.Uri) => view === "code" && uri instanceof vscode.Uri ?
                    vscode.window.showTextDocument(uri, {preview:false}) : openDesign(ctx, view))),
        ...(["circuit", "pcb", "simulation"] as const).map(view =>
            vscode.window.registerWebviewPanelSerializer("peripheralPretender." + view, {
                async deserializeWebviewPanel(panel) {
                    panel.webview.options = {enableScripts:true};
                    trackPanel(view, panel);
                    await open(ctx, undefined, view);
                }
            })),
        changed.event(() => {
            if (!engine) return;
            const port = engine.port;
            for (const [view, p] of panels) if (panelPorts.get(view) !== port) {
                panelPorts.set(view, port);
                void pageHtml(port, view).then(html => {
                    if (engine?.port === port && panels.get(view) === p) p.webview.html = html;
                }).catch(error => log.error(String(error)));
            }
        }),
        vscode.commands.registerCommand("peripheralPretender.openBeside", async (view?: string) => {
            const picked = ["circuit","pcb","simulation","code","chat"].includes(view || "") ? view :
                await vscode.window.showQuickPick(["Circuit", "PCB", "Simulation", "Code", "Chat"], {placeHolder:"Open workspace beside this editor"});
            if (picked) await openDesign(ctx, picked.toLowerCase() as DesignView | "code" | "chat", true);
        }),
        vscode.commands.registerCommand("peripheralPretender.closeTools", () => vscode.commands.executeCommand("workbench.action.closePanel")),
        vscode.commands.registerCommand("peripheralPretender.showInspector", () => docks.reveal("inspector")),
        vscode.commands.registerCommand("peripheralPretender.showConsole", () => docks.reveal("console")),
        vscode.commands.registerCommand("peripheralPretender.showTimeline", () => docks.reveal("timeline")),
        vscode.commands.registerCommand("peripheralPretender.open",
                                        (board?: string) => open(ctx, board)),
        vscode.commands.registerCommand(
            "peripheralPretender.switchBoard", async () => {
                const board = await pickBoard(layout(ctx).root, true);
                if (board) {
                    await open(ctx, board);
                }
            }),
        vscode.commands.registerCommand("peripheralPretender.runElf",
                                        (uri?: vscode.Uri) => runElf(ctx, uri)),
        vscode.commands.registerCommand("peripheralPretender.stop", () => {
            stopEngine();
            for (const p of panels.values()) p.dispose();
        }),
        vscode.commands.registerCommand("peripheralPretender.installPack",
                                        () => installPack(ctx)),
        vscode.commands.registerCommand("peripheralPretender.showLog",
                                        () => log.show()),
        vscode.commands.registerCommand("peripheralPretender.debug", () =>
            vscode.debug.startDebugging(
                vscode.workspace.workspaceFolders?.[0],
                { type: "twin", request: "launch", name: "Debug on the twin" })),
        { dispose: stopEngine }, changed);
    registerLauncher(ctx, () => open(ctx));
    refresh();
    registerDebug(ctx, {
        log,
        port: () => engine?.port,
        board: () => engine?.board,
        boards: () => boards(layout(ctx).root),
        pickBoard: (only) => pickBoard(layout(ctx).root, false, only),
        open: (board) => open(ctx, board),
        gdb: () => gdbOrInstall(ctx),
    });
    registerMcp(ctx);
    return { port: () => engine?.port };
}

/*
 * The MCP server (tools/pp_mcp), for the assistants in VS Code: they drive
 * the bench the user sees. VS Code 1.101 brought the provider API; older
 * ones go without.
 */
const mcpChanged = new vscode.EventEmitter<void>();

function registerMcp(ctx: vscode.ExtensionContext): void {
    const lm = (vscode as any).lm;
    const Def = (vscode as any).McpStdioServerDefinition;
    if (!lm?.registerMcpServerDefinitionProvider || !Def) {
        return;
    }
    ctx.subscriptions.push(lm.registerMcpServerDefinitionProvider(
        "peripheralPretender.mcp", {
            onDidChangeMcpServerDefinitions: mcpChanged.event,
            provideMcpServerDefinitions: () => {
                const lay = layout(ctx);
                const env: Record<string, string> = {};
                if (!findFile(lay.root, "tools/pp_mcp/__main__.py")) {
                    return [];  /* the assistant pack is not installed */
                }
                for (const k of ["PP_WEB_BENCH_DIR", "PP_QEMU", "PP_QEMU_AVR",
                                 "PP_MSYS2_BIN", "PP_PACKS", "PP_PACK_INDEX",
                                 "PYTHONNOUSERSITE", "PYTHONUNBUFFERED"]) {
                    if (lay.env[k]) {
                        env[k] = lay.env[k] as string;
                    }
                }
                const def = new Def("Peripheral Pretender", lay.python,
                                    ["-m", "tools.pp_mcp"], env,
                                    ctx.extension.packageJSON.version);
                def.cwd = vscode.Uri.file(lay.root);
                return [def];
            },
        }));
}

export async function deactivate(): Promise<void> {
    stopEngine();
    await hardwareHost().stop();
}
