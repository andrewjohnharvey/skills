#!/usr/bin/env python3
"""Read Git objects, never check out or execute target code. Python 3.10+."""
import argparse
import ast
import collections
import datetime
import html
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile
from urllib.parse import quote


def run(args, cwd=None):
    env = dict(os.environ, GIT_OPTIONAL_LOCKS='0', GIT_NO_REPLACE_OBJECTS='1', GIT_TERMINAL_PROMPT='0')
    return subprocess.check_output(args, cwd=cwd, env=env, stderr=subprocess.PIPE, timeout=120)


def git(repo, *args):
    return run(['git', '-c', 'core.hooksPath=/dev/null', '-c', 'core.fsmonitor=false', '-C', str(repo), *args])


def sha(repo, ref):
    return git(repo, 'rev-parse', '--verify', '--end-of-options', ref + '^{commit}').decode().strip()


def select(repo, base, head, direct=False):
    base, head = sha(repo, base), sha(repo, head)
    bases = [] if direct else git(repo, 'merge-base', '--all', base, head).decode().split()
    if not direct and len(bases) != 1:
        raise ValueError('Expected one merge base; deepen history or explicitly use --direct for a two-tree comparison')
    return dict(base_tip=base, head=head, before=base if direct else bases[0], comparison='direct' if direct else 'merge-base', merge_bases=bases)


def changes(repo, before, head):
    parts = git(repo, 'diff', '--no-ext-diff', '--no-textconv', '--name-status', '-z', '-M', before, head, '--').decode('utf-8', 'surrogateescape').split('\0')
    result = []
    i = 0
    while i < len(parts) and parts[i]:
        status, old = parts[i:i+2]
        i += 2
        new = old
        if status[0] in 'RC':
            new = parts[i]
            i += 1
        result.append(dict(status=status, before=None if status[0] == 'A' else old, after=None if status[0] == 'D' else new))
    return result


def test_file(p):
    return bool(re.search(r'(^|/)(tests?|__tests__)(/|$)|(^|/)(test_[^/]+|[^/]+_test\.[^/]+)$|\.(test|spec)\.', p))


def tree(repo, rev):
    result = {}
    for entry in git(repo, 'ls-tree', '-r', '-z', '-l', rev).split(b'\0'):
        if not entry:
            continue
        meta, path = entry.split(b'\t', 1)
        mode, kind, oid, size = meta.split()
        if kind == b'blob' and mode != b'120000':
            result[path.decode('utf-8', 'surrogateescape')] = (oid.decode(), int(size))
    return result


def extract(repo, rev):
    files = tree(repo, rev)
    edges, limitations = [], []
    for p, (oid, size) in files.items():
        suffix = PurePosixPath(p).suffix
        if suffix not in ('.py', '.js', '.jsx', '.ts', '.tsx', '.mjs', '.cjs'):
            continue
        if size > 200_000:
            limitations.append(f'{p}: exceeds 200 KB extraction limit')
            continue
        content = git(repo, 'cat-file', 'blob', oid).decode('utf-8', 'replace')
        imports = []
        if suffix == '.py':
            try:
                parsed = ast.parse(content)
            except (SyntaxError, ValueError):
                limitations.append(f'{p}: Python syntax unsupported by this interpreter')
                continue
            for n in ast.walk(parsed):
                if isinstance(n, ast.Import):
                    imports.extend((a.name, n.lineno, 0) for a in n.names)
                elif isinstance(n, ast.ImportFrom):
                    imports.append((n.module or '', n.lineno, n.level))
                    imports.extend(('.'.join(filter(None, [n.module, a.name])), n.lineno, n.level) for a in n.names if a.name != '*')
        else:
            # Conservative evidence candidates, not a JS parser: comments can match.
            pattern = r'''(?:\b(?:import|export)\s+(?:[^;\n]*?\s+from\s+)?|\brequire\s*\(\s*)['"]([^'"\n]+)['"]'''
            imports = [(m.group(1), content[:m.start()].count('\n')+1, 0) for m in re.finditer(pattern, content)]
        for spec, line, level in imports:
            if suffix == '.py':
                parent = PurePosixPath(p).parent
                if level:
                    for _ in range(level-1):
                        parent = parent.parent
                    raw = str(parent / spec.replace('.', '/'))
                else:
                    raw = spec.replace('.', '/')
                candidates = [raw+'.py', raw+'/__init__.py']
            elif spec.startswith('.'):
                raw = os.path.normpath(str(PurePosixPath(p).parent / spec)).replace(os.sep, '/')
                stem = str(PurePosixPath(raw).with_suffix('')) if PurePosixPath(raw).suffix in ('.js', '.jsx', '.mjs') else raw
                candidates = [raw] + [stem+x for x in ('.ts','.tsx','.js','.jsx','.mjs','.cjs')] + [raw+'/index'+x for x in ('.ts','.tsx','.js','.jsx')]
            else:
                candidates = []
            target = next((c for c in candidates if c in files), None)
            edges.append(dict(source=p, target=target, specifier=spec, line=line, kind='Python import' if suffix=='.py' else 'JS/TS import candidate'))
    return dict(files=list(files), edges=edges, limitations=limitations)


def reachable(graph, changed):
    adjacency = collections.defaultdict(set)
    for e in graph['edges']:
        if e['target']:
            adjacency[e['source']].add(e['target'])
    paths = []
    for test in sorted(p for p in graph['files'] if test_file(p)):
        queue = collections.deque([[test]])
        seen = {test}
        while queue:
            path = queue.popleft()
            if path[-1] in changed and path[-1] != test:
                paths.append(path)
                break
            for target in sorted(adjacency[path[-1]] - seen):
                seen.add(target)
                queue.append(path+[target])
    return paths


def esc(value):
    return html.escape(str(value), quote=True)


def link(remote, rev, path, line=1):
    label = esc(path) + ':' + str(line)
    if not remote:
        return label + ' (local Git object)'
    url = remote + '/blob/' + rev + '/' + quote(path, safe='/') + '#L' + str(line)
    return '<a href="'+esc(url)+'">'+label+'</a>'


def diagram(nodes, edges, title):
    nodes = sorted(nodes)
    if not nodes:
        return '<p>No modules in this scope.</p>'
    height = max(100, len(nodes)*52)
    positions = {p: i*52+24 for i,p in enumerate(nodes)}
    svg = f'<svg role="img" aria-label="{esc(title)}" viewBox="0 0 640 {height}" width="640" height="{height}"><title>{esc(title)}</title><defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0 0L10 5L0 10" fill="#667"/></marker></defs>'
    for a,b in sorted(set(edges)):
        if a in positions and b in positions:
            y,z = positions[a],positions[b]
            svg += f'<path d="M480 {y} Q610 {(y+z)/2} 480 {z}" fill="none" stroke="#667" marker-end="url(#arrow)"/>'
    for p,y in positions.items():
        svg += f'<rect x="8" y="{y-18}" width="472" height="36" rx="5" fill="#eef2ff" stroke="#64748b"/><text x="16" y="{y+5}" font-size="12">{esc(p)}</text>'
    return '<div class="diagram">'+svg+'</svg></div>'


def render(data, remote):
    revs = data['revisions']
    body = '<h1>PR architecture report</h1><nav><a href="#inventory">Changes</a> · <a href="#overview">Overview</a> · <a href="#details">Details</a> · <a href="#tests">Tests</a> · <a href="#review">Review</a></nav>'
    body += '<p>Deterministic Git facts and static import evidence. No target code or tests executed.</p><pre>'+esc(json.dumps(revs, indent=2))+'</pre>'
    body += '<h2 id="inventory">Complete change inventory</h2><table><tr><th>Status</th><th>Before</th><th>After</th><th>Type</th></tr>'
    for c in data['changes']:
        body += '<tr><td>'+esc(c['status'])+'</td><td>'+(link(remote,revs['before'],c['before']) if c['before'] else '—')+'</td><td>'+(link(remote,revs['head'],c['after']) if c['after'] else '—')+'</td><td>'+('Test' if test_file(c['after'] or c['before']) else 'Source/config/other')+'</td></tr>'
    body += '</table><p>R = Git similarity-based rename; it does not prove semantic identity. Binary and unsupported files remain in this inventory.</p><h2 id="overview">Before / after overview</h2><div class="pair">'
    for side, name in [('before','Before'),('after','After')]:
        graph = data[side]
        changed = {c[side] for c in data['changes'] if c[side]}
        scoped = [e for e in graph['edges'] if e['source'] in changed or e['target'] in changed]
        group = lambda p: str(PurePosixPath(p).parent)
        nodes = {group(p) for p in changed}
        edges = {(group(e['source']),group(e['target'])) for e in scoped if e['target']}
        nodes.update(p for edge in edges for p in edge)
        shown = sorted(nodes)[:24]
        body += '<section><h3>'+name+'</h3>'+diagram(shown,edges,name+' directory dependency overview')+f'<p>Directory groups: {len(shown)}/{len(nodes)} shown. Complete evidence in JSON and detail tables.</p></section>'
    body += '</div><h2 id="details">Changed modules and one-hop neighbors</h2>'
    for i,c in enumerate(data['changes']):
        body += '<details><summary>'+esc(c['status']+' '+(c['after'] or c['before']))+'</summary><div class="pair">'
        for side,name,rev in [('before','Before',revs['before']),('after','After',revs['head'])]:
            p = c[side]
            body += '<section><h3>'+name+'</h3>'
            if p:
                edges = [e for e in data[side]['edges'] if e['source']==p or e['target']==p]
                neighbors = sorted({e['source'] for e in edges}|{e['target'] for e in edges if e['target']}-{p})
                nodes = [p]+[n for n in neighbors if n!=p][:11]
                body += diagram(nodes,[(e['source'],e['target']) for e in edges if e['target']],name+' '+p)+f'<p>At most 12 modules drawn; {len(edges)} evidence edges listed below. Neighbors are direct imports/importers.</p><ul>'
                for e in edges:
                    body += '<li>'+link(remote,rev,e['source'],e['line'])+' → '+(link(remote,rev,e['target']) if e['target'] else esc(e['specifier'])+' (unresolved/external)')+' — '+esc(e['kind'])+'</li>'
                body += '</ul>'
            else:
                body += '<p>Absent at this revision.</p>'
            body += '</section>'
        body += '</div><h3>Committed diff</h3><pre>'+esc(data['diffs'][i])+'</pre></details>'
    def edge_key(e):
        return (e['source'],e['target'] or e['specifier'],e['kind'])
    old = {edge_key(e) for e in data['before']['edges']}
    new = {edge_key(e) for e in data['after']['edges']}
    body += '<h3>Dependency changes</h3><p>Import candidates, not runtime calls. Renames can appear as removed and added edges.</p><pre>'+esc(json.dumps({'added':sorted(new-old),'removed':sorted(old-new)},indent=2))+'</pre>'
    body += '<h2 id="tests">Test evidence</h2><p>Test changes are tagged in the inventory using path heuristics. Structural reachability below follows resolved imports transitively and records one shortest path per test. It does not establish assertions, execution, line coverage, or behavior coverage.</p>'
    for side in ('before','after'):
        body += '<h3>'+side.title()+'</h3><pre>'+esc(json.dumps(data['test_paths'][side],indent=2))+'</pre>'
    body += '<p><strong>Executed tests / actual coverage: not run; no coverage evidence supplied.</strong></p><h2 id="review">Risk and review questions</h2><ul><li>Do added dependencies introduce coupling or cross a documented seam?</li><li>Do renamed/deleted modules leave dynamic consumers or external integrations behind?</li><li>Do changed interfaces have behavioral assertions through their callers?</li><li>Do config, dependency manifests, migrations, or deployment changes need separate validation?</li></ul><p>These are review prompts, not verified defects.</p><h3>AI interpretation</h3><p>Not supplied by the deterministic helper. The skill may add a clearly labeled, evidence-linked interpretation section.</p><h3>Limits and uncertainty</h3><p>Python AST import extraction; JS/TS regex import candidates may include comments and miss multiline/dynamic patterns. Relative paths only for JS/TS; aliases, package exports, Python src roots, namespace packages, reflection, DI, runtime calls, generated code, submodules, symlinks and unsupported languages are not resolved. A missing edge is not evidence of no dependency. Static imports do not reconstruct full runtime architecture. All files are inventoried; source extraction excludes blobs over 200 KB. Diff display is capped at 100 KB per file.</p><pre>'+esc(json.dumps({s:data[s]['limitations'] for s in ('before','after')},indent=2))+'</pre>'
    return '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'"><title>PR architecture report</title><style>body{font:16px/1.6 system-ui;margin:2rem auto;padding:0 1rem;max-width:1400px;color:#172033;background:#fafafa}a{color:#214aaf}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ccd;padding:.5rem;text-align:left;overflow-wrap:anywhere}.pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:1rem}section,details{min-width:0;box-sizing:border-box;border:1px solid #ccd;border-radius:8px;padding:1rem;margin:1rem 0;background:white}summary{cursor:pointer;font-weight:bold}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#eef1f5;padding:1rem}.diagram{overflow:auto;max-width:100%}svg{max-width:none}li{overflow-wrap:anywhere}@media(max-width:800px){.pair{grid-template-columns:minmax(0,1fr)}}</style><main>'+body+'</main></html>'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', required=True, type=Path)
    parser.add_argument('--pr', help='GitHub PR number or https://github.com/owner/repo/pull/number')
    parser.add_argument('--base')
    parser.add_argument('--head')
    parser.add_argument('--direct', action='store_true', help='Compare base tree directly rather than merge base (explicit refs only)')
    parser.add_argument('--source-url', help='HTTPS GitHub repository URL for pinned source links')
    parser.add_argument('--output', type=Path, help='New output directory outside the target repository')
    args = parser.parse_args()
    repo = args.repo.resolve()
    if args.pr and (args.base or args.head or args.direct):
        parser.error('--pr cannot be combined with refs or --direct')
    if not args.pr and not (args.base and args.head):
        parser.error('Provide --pr or both --base and --head')
    remote = args.source_url
    pr = None
    temp = None
    if args.pr:
        if not re.fullmatch(r'[1-9][0-9]*|https://github\.com/[\w.-]+/[\w.-]+/pull/[1-9][0-9]*',args.pr):
            parser.error('Unsupported PR identifier')
        pr = json.loads(run(['gh','pr','view',args.pr,'--json','url,baseRefOid,headRefOid'],cwd=repo))
        remote = pr['url'].split('/pull/')[0]
        temp = tempfile.TemporaryDirectory(prefix='pr-architecture-objects-')
        inspection = Path(temp.name)/'objects.git'
        run(['git','init','--bare','--template=',str(inspection)])
        # Separate object store, pinned OIDs; never fetch into the user's checkout.
        for oid in (pr['baseRefOid'],pr['headRefOid']):
            if not re.fullmatch('[0-9a-f]{40}',oid):
                raise ValueError('Invalid PR commit OID')
            git(inspection,'fetch','--no-tags',remote+'.git',oid)
        refs = select(inspection,pr['baseRefOid'],pr['headRefOid'])
    else:
        inspection = repo
        refs = select(repo,args.base,args.head,args.direct)
    if remote and not re.fullmatch(r'https://github\.com/[\w.-]+/[\w.-]+',remote):
        parser.error('--source-url must be an HTTPS GitHub repository URL (no .git suffix)')
    output = (args.output or Path(tempfile.gettempdir())/('pr-architecture-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f'))).resolve()
    root = Path(git(repo,'rev-parse','--show-toplevel').decode().strip()).resolve()
    if output == root or root in output.parents:
        parser.error('Output must be outside the target checkout')
    data = dict(revisions=refs, pr=pr, changes=changes(inspection,refs['before'],refs['head']))
    data['before'] = extract(inspection,refs['before'])
    data['after'] = extract(inspection,refs['head'])
    data['test_paths'] = {s:reachable(data[s],{c[s] for c in data['changes'] if c[s]}) for s in ('before','after')}
    data['diffs'] = []
    for c in data['changes']:
        paths = list(dict.fromkeys(p for p in (c['before'],c['after']) if p))
        diff = git(inspection,'diff','--no-ext-diff','--no-textconv','--no-color','-M',refs['before'],refs['head'],'--',*[':(literal)'+p for p in paths]).decode('utf-8','replace')
        data['diffs'].append(diff[:100_000]+('\n[Diff truncated]' if len(diff)>100_000 else ''))
    output.mkdir(parents=True,exist_ok=False)
    (output/'evidence.json').write_text(json.dumps(data,indent=2,ensure_ascii=True))
    (output/'report.html').write_text(render(data,remote),encoding='utf-8',errors='xmlcharrefreplace')
    print(output/'report.html')
    if temp:
        temp.cleanup()


if __name__ == '__main__':
    try:
        main()
    except (subprocess.CalledProcessError,subprocess.TimeoutExpired,ValueError) as exc:
        raise SystemExit(f'Inspection failed (no target code executed): {exc}')
