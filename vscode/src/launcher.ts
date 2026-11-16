import * as vscode from "vscode";

/** VS Code activity-bar entries require a view container. Use it only as a
 * launcher: close its sidebar immediately and open the workbench editor. */
export function registerLauncher(ctx: vscode.ExtensionContext,
                                 open: () => Promise<boolean>): void {
    const view = vscode.window.createTreeView("peripheralPretender.launcher", {
        treeDataProvider: {
            getChildren: () => [],
            getTreeItem: (item: vscode.TreeItem) => item,
        },
    });
    let opening = false;
    const launch = async () => {
        if (!view.visible || opening) return;
        opening = true;
        try {
            await vscode.commands.executeCommand("workbench.action.closeSidebar");
            await open();
        } finally {
            opening = false;
        }
    };
    const show = () => void launch().catch(error =>
        vscode.window.showErrorMessage(`Peripheral Pretender: ${String(error)}`));
    ctx.subscriptions.push(view, view.onDidChangeVisibility(show));
    show();
}
