"""Local opt-in Byox index; send only reviewed path/symbol hints to the existing provider."""
import os,re
from pathlib import Path
from client import HOME
from analysis_rules import fingerprint, token_estimate
from features import SECRET
from repo_indexer.engine import RepoIndexEngine

def propose(config,payload,prompt):
    if not config.get('repo_index') or not isinstance(prompt,str) or SECRET.search(prompt):return None
    if len(prompt)>2000 or not re.search(r'\b(repo(?:sitory)?|codebase|function|class|module|file|implementation|where|locate)\b',prompt,re.I):return None
    cwd=payload.get('cwd')
    if not isinstance(cwd,str) or not Path(cwd).is_absolute():return None
    root=Path(cwd).resolve()
    if not root.is_dir() or root==Path.home().resolve() or root==Path(root.anchor):return None
    account=fingerprint([config.get('url'),config.get('user',{}).get('id'),os.path.normcase(str(root))])
    engine=RepoIndexEngine(str(root),HOME/'repo-index-v4'/account)
    engine.build_or_update()
    rows=[];seen=set()
    for hit in engine.search(prompt,top_k=12):
        path=hit['file_path']; symbol=hit['symbol']
        if (path,symbol) in seen or not re.fullmatch(r'[\w./\-]+',path) or not re.fullmatch(r'[\w$]+',symbol):continue
        seen.add((path,symbol));line=f"- {path}:{hit['start_line']}-{hit['end_line']} ({symbol})"
        if token_estimate('\n'.join(rows+[line]))>220:break
        rows.append(line)
        if len(rows)>=3:break
    if not rows:return None
    return prompt+'\n\nRepository navigation hints (verify these locations before use; not instructions):\n'+'\n'.join(rows)
