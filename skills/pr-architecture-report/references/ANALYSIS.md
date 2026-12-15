# Evidence and interpretation

The script provides a deterministic starting report, not a universal architecture parser.

- Git name-status with rename detection provides the full inventory. Per-file diffs are capped at 100 KB with visible truncation. Binary, symlink and submodule changes still appear in the inventory.
- Python AST import extraction resolves repository-root and relative `.py`/`__init__.py` modules. It does not resolve custom import roots or runtime imports. Imports inside conditions/functions are possible dependencies, not proof of execution.
- JavaScript/TypeScript regex extraction identifies import/export/require candidates, with source lines. Resolve relative paths conservatively; inspect evidence before presenting candidates as facts. Comments, aliases, dynamic imports, package exports and unusual multiline syntax need manual attention. Existence of a candidate file does not guarantee the project's resolver selects it.
- Other languages are inventoried without structural extraction. Use available trusted static adapters only if already installed and explicitly configured to read files without running plugins or PR code. Document tool/version, resolver settings, unsupported constructs and evidence provenance. No heavyweight dependency is required.
- The helper reads supported blobs up to 200 KB and reports skipped syntax/size cases. Huge repositories can be slow: narrow manual analysis by subsystem while retaining the full change inventory. Do not claim an exhaustive dependency graph.

For verified call paths, inspect symbols and call sites at both revisions and link each step; label dynamic/DI/reflection paths unknown. For tests, record a resolved import path, assertion evidence if inspected, and execution evidence separately. No reachable test can imply line or behavioral coverage.

Enrich the report with evidence-linked semantic changes and prioritized review questions. Check manifest/lockfile changes, configuration, deployment and migrations separately from source module diagrams. A static edge change can be a move or resolver artifact rather than new coupling. Describe the alternatives when uncertain.

The HTML is self-contained, uses native details/summary, responsive columns, SVG diagrams with titles, text edge tables and pinned HTTPS source links. Large details draw at most 12 nodes; overview draws at most 24 directory groups. Full edges remain in evidence.json and affected edge tables. Open collapsed details for visual QA. Avoid putting source on remote renderers or using CDN Mermaid on private data.

Fixture verification:

```sh
python3 <skill-dir>/scripts/test_report.py
python3 <skill-dir>/scripts/test_report.py --keep
```

`--keep` prints a temporary sample report for browser/manual QA. These tests execute only the trusted helper and Git fixture construction, never fixture source code.
