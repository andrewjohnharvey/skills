#!/usr/bin/env python3
"""Integration fixture: no fixture source is executed."""
import argparse
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE = Path(__file__).parent
spec = importlib.util.spec_from_file_location('report', HERE/'report.py')
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)


def check():
    root = Path(tempfile.mkdtemp(prefix='pr-architecture-fixture-'))
    repo = root/'repo'
    repo.mkdir()
    def g(*args):
        return report.git(repo,*args).decode().strip()
    def write(p,text):
        (repo/p).parent.mkdir(parents=True,exist_ok=True)
        (repo/p).write_text(text)
    def commit(message):
        g('add','--all')
        g('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-m',message)
        return g('rev-parse','HEAD')
    g('init','--template=')
    write('lib/old.py','def value():\n    return 1\n')
    write('lib/deleted.py','obsolete = True\n')
    write('lib/client.py','from .old import value\n')
    write('tests/test_client.py','import lib.client\n')
    write('package.json','{"scripts":{"postinstall":"touch PWNED"}}\n')
    ancestor = commit('ancestor')
    g('branch','base')
    g('mv','lib/old.py','lib/new.py')
    g('rm','lib/deleted.py')
    write('lib/client.py','from .new import value\n')
    write('lib/<img onerror=alert(1)>.py','payload = "</pre><script>alert(1)</script>"\n')
    write('tests/test_new.py','import lib.new\n')
    head = commit('PR head')
    g('checkout','base')
    write('base-only.py','x = 1\n')
    base = commit('base advanced independently')
    write('base-only.py','dirty = True\n')
    write('untracked.txt','preserve me\n')
    before_status = report.git(repo,'status','--porcelain=v1','-z')
    out = root/'report'
    subprocess.check_call(['python3',str(HERE/'report.py'),'--repo',str(repo),'--base',base,'--head',head,'--source-url','https://github.com/example/fixture','--output',str(out)])
    data = json.loads((out/'evidence.json').read_text())
    assert data['revisions']['before'] == ancestor
    assert data['revisions']['base_tip'] == base
    assert data['revisions']['head'] == head
    assert not any(c['after']=='base-only.py' for c in data['changes'])
    assert any(c['status'].startswith('R') and c['before']=='lib/old.py' and c['after']=='lib/new.py' for c in data['changes'])
    assert any(c['status']=='D' and c['before']=='lib/deleted.py' and c['after'] is None for c in data['changes'])
    assert ['tests/test_client.py','lib/client.py'] in data['test_paths']['after']
    assert ['tests/test_new.py','lib/new.py'] in data['test_paths']['after']
    page = (out/'report.html').read_text()
    assert '<script>' not in page and '<img onerror' not in page
    assert '&lt;script&gt;' in page and '&lt;img onerror' in page
    assert '/blob/'+ancestor+'/lib/deleted.py#L1' in page
    assert '/blob/'+head+'/lib/client.py#L1' in page
    assert '%3Cimg%20onerror%3Dalert%281%29%3E.py' in page
    assert '<svg role="img"' in page and '<details>' in page and '@media' in page
    assert 'cdn.' not in page and '<script' not in page
    assert before_status == report.git(repo,'status','--porcelain=v1','-z')
    assert (repo/'base-only.py').read_text() == 'dirty = True\n'
    assert (repo/'untracked.txt').read_text() == 'preserve me\n'
    assert not (repo/'PWNED').exists()
    assert report.select(repo,base,head,True)['before']==base
    # Filenames are literal pathspecs, including brackets/wildcards.
    write('literal[1]*.py','x = 2\n')
    special = commit('literal path')
    output2 = root/'literal-report'
    subprocess.check_call(['python3',str(HERE/'report.py'),'--repo',str(repo),'--base',base,'--head',special,'--output',str(output2)])
    evidence2=json.loads((output2/'evidence.json').read_text())
    idx=next(i for i,c in enumerate(evidence2['changes']) if c['after']=='literal[1]*.py')
    assert '+x = 2' in evidence2['diffs'][idx]
    print('PASS: merge-base, pinned refs, rename/deletion, test paths, literal filenames, escaping, links, offline responsive SVG/details, dirty checkout, no lifecycle execution')
    return root,out


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--keep',action='store_true')
    args=p.parse_args()
    root,out=check()
    if args.keep:
        print('Sample: '+str(out/'report.html'))
    else:
        shutil.rmtree(root)
