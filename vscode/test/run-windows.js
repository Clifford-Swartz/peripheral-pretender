// Disposable profile; never touches the user's working VS Code window.
const fs=require('fs'),path=require('path');
const {runTests}=require('@vscode/test-electron');
async function main(){
 const root=path.resolve(__dirname,'..');
 const profile=fs.mkdtempSync(path.resolve(root,'../../windows-vscode-'));
 await runTests({vscodeExecutablePath:process.env.VSCODE_EXE,extensionDevelopmentPath:root,
  extensionTestsPath:path.join(__dirname,'windows-suite.js'),launchArgs:[
   '--user-data-dir',path.join(profile,'user'),'--extensions-dir',path.join(profile,'extensions'),
   '--disable-workspace-trust','--skip-welcome','--skip-release-notes',profile]});
}
main().catch(e=>{console.error(e);process.exitCode=1;});
