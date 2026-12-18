"""Install dedicated workspace hooks, with explicit user consent."""
import argparse,json,sys,shlex,os,secrets,tempfile
from pathlib import Path
from runtime_command import command

def install(workspace,legacy=False,transform=False,explicit_mode=False,replace=False):
    root=Path(workspace).resolve()
    if not root.is_dir(): raise ValueError('Choose an existing workspace folder')
    path=root/'.github'/'hooks'/'ai-receipt.json';path.parent.mkdir(parents=True,exist_ok=True)
    args=command('hook.py')
    def ps(s): return "'"+str(s).replace("'","''")+"'"
    events={'UserPromptSubmit':'prompt','PreToolUse':'tool_pre','PostToolUse':'tool_post','Stop':'stop','PreCompact':'precompact'} if legacy else {'userPromptSubmitted':'prompt','preToolUse':'tool_pre','postToolUse':'tool_post','postToolUseFailure':'tool_failure','agentStop':'stop','preCompact':'precompact'}
    if transform and not legacy:
        events['userPromptSubmitted']='reuse_prompt';events['userPromptTransformed']='transform'
    mode_arg=(' legacy' if legacy else ' modern') if explicit_mode else ''
    config={'version':1,'hooks':{event:[{'type':'command','powershell':'& '+' '.join(map(ps,args))+f' {kind}{mode_arg}','bash':shlex.join(args)+f' {kind}{mode_arg}',**({'timeout':60} if legacy else {'timeoutSec':60})}] for event,kind in events.items()}}
    if path.exists():
        old=json.loads(path.read_text(encoding='utf-8-sig'))
        if old.get('disableAllHooks') is True: config['disableAllHooks'] = True
        if old==config: return path
        if not replace: raise ValueError(f'Existing hook differs: {path}. Review it or use --replace to back it up and replace it.')
        backup=path.with_name('ai-receipt.json.backup-'+secrets.token_hex(6))
        backup.write_bytes(path.read_bytes())
    fd,tmp=tempfile.mkstemp(prefix='ai-receipt-',suffix='.tmp',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f: json.dump(config,f,indent=2)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)
    exclude=root/'.git'/'info'/'exclude'
    if exclude.exists():
        data=exclude.read_text(encoding='utf-8')
        patterns=['/.github/hooks/ai-receipt.json','/.github/hooks/ai-receipt.json.backup-*']
        missing=[p for p in patterns if p not in data.splitlines()]
        if missing:exclude.write_text(data+'\n'+'\n'.join(missing)+'\n',encoding='utf-8')
    return path
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('workspace');p.add_argument('--legacy',action='store_true');p.add_argument('--transform',action='store_true');p.add_argument('--replace',action='store_true');a=p.parse_args();print('Installed:',install(a.workspace,a.legacy,a.transform,explicit_mode=True,replace=a.replace))
