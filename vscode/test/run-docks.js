// Focused integration runner; never uses the user's VS Code profile.
const fs=require('fs'),path=require('path');
const {runTests}=require('@vscode/test-electron');
async function main(){
    const root=path.resolve(__dirname,'..');
    const profile=fs.mkdtempSync(path.resolve(root,'../../dock-vscode-'));
    await runTests({vscodeExecutablePath:process.env.VSCODE_EXE,
        extensionDevelopmentPath:root,extensionTestsPath:path.join(__dirname,'docks-suite.js'),
        launchArgs:['--user-data-dir',path.join(profile,'user'),'--extensions-dir',path.join(profile,'extensions'),
            '--disable-workspace-trust','--skip-welcome','--skip-release-notes',profile]});
}
main().catch(e=>{console.error(e);process.exitCode=1;});
