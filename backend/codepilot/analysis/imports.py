"""Import specifier resolution against an in-memory snapshot path set.

Never touches the file system and never consults node_modules: a specifier resolves to a
local file only if that exact path exists in the snapshot tree. Supported:

  * relative specifiers (`./x`, `../x`), with extension and `index` probing
  * the NodeNext convention of writing `.js` for a `.ts` source (`./a.js` -> `./a.ts`)
  * tsconfig/jsconfig `compilerOptions.paths` patterns with one `*`, and `baseUrl`
  * Node built-ins (`fs`, `node:fs`) and bare package specifiers (reported as external)

Not supported (reported as unresolved with a reason): `extends` chains in tsconfig,
package.json `exports`/`imports` maps, workspace packages, absolute specifiers.
"""

from __future__ import annotations

import posixpath
from dataclasses import dataclass, field

NODE_BUILTINS = frozenset(
    [
        "assert",
        "async_hooks",
        "buffer",
        "child_process",
        "cluster",
        "console",
        "constants",
        "crypto",
        "dgram",
        "diagnostics_channel",
        "dns",
        "domain",
        "events",
        "fs",
        "fs/promises",
        "http",
        "http2",
        "https",
        "inspector",
        "module",
        "net",
        "os",
        "path",
        "path/posix",
        "path/win32",
        "perf_hooks",
        "process",
        "punycode",
        "querystring",
        "readline",
        "repl",
        "stream",
        "stream/promises",
        "string_decoder",
        "sys",
        "timers",
        "timers/promises",
        "tls",
        "trace_events",
        "tty",
        "url",
        "util",
        "util/types",
        "v8",
        "vm",
        "wasi",
        "worker_threads",
        "zlib",
        "test",
    ]
)

EXTENSIONS = (".ts", ".tsx", ".mts", ".cts", ".d.ts", ".js", ".jsx", ".mjs", ".cjs", ".json")
JS_TO_TS = {".js": (".ts", ".tsx"), ".jsx": (".tsx",), ".mjs": (".mts",), ".cjs": (".cts",)}


@dataclass(frozen=True)
class Resolution:
    kind: str  # local | external | builtin | unresolved
    target: str | None = None  # local path, or package / builtin name
    reason: str | None = None


@dataclass
class AliasConfig:
    """Path mapping from one tsconfig/jsconfig, with paths made repository-relative."""

    config_dir: str  # "" for repository root
    base_url: str | None  # repository-relative directory, or None
    paths: dict[str, list[str]] = field(default_factory=dict)
    extends: str | None = None


def package_name(spec: str) -> str:
    parts = spec.split("/")
    if spec.startswith("@") and len(parts) >= 2:
        return "/".join(parts[:2])
    return parts[0]


def _join(*parts: str) -> str:
    joined = posixpath.normpath(posixpath.join(*[p for p in parts if p]))
    return "" if joined == "." else joined


def make_alias_config(
    config_path: str, base_url: str | None, paths: dict[str, list[str]], extends: str | None
) -> AliasConfig:
    config_dir = posixpath.dirname(config_path)
    base = _join(config_dir, base_url) if base_url is not None else None
    return AliasConfig(config_dir=config_dir, base_url=base, paths=paths, extends=extends)


class Resolver:
    def __init__(self, files: set[str], aliases: list[AliasConfig] | None = None) -> None:
        self.files = files
        # nearest config wins: sort by depth, deepest first
        self.aliases = sorted(
            aliases or [], key=lambda a: a.config_dir.count("/") + (1 if a.config_dir else 0), reverse=True
        )

    def _probe(self, base: str) -> str | None:
        if base.startswith("..") or base.startswith("/"):
            return None
        if base in self.files:
            return base
        root, ext = posixpath.splitext(base)
        for ts_ext in JS_TO_TS.get(ext, ()):
            if root + ts_ext in self.files:
                return root + ts_ext
        for e in EXTENSIONS:
            if base + e in self.files:
                return base + e
        for e in EXTENSIONS:
            candidate = _join(base, "index" + e)
            if candidate in self.files:
                return candidate
        return None

    def _alias_for(self, importer: str) -> AliasConfig | None:
        for a in self.aliases:
            if a.config_dir == "" or importer == a.config_dir or importer.startswith(a.config_dir + "/"):
                return a
        return None

    def resolve(self, importer: str, spec: str) -> Resolution:
        if not spec:
            return Resolution("unresolved", reason="empty specifier")
        if spec.startswith("node:"):
            return Resolution("builtin", target=spec[5:])
        if spec in NODE_BUILTINS:
            return Resolution("builtin", target=spec)
        if spec.startswith("/"):
            return Resolution("unresolved", reason="absolute specifiers are not resolved")
        if spec.startswith(("./", "../")) or spec in (".", ".."):
            joined = posixpath.normpath(posixpath.join(posixpath.dirname(importer), spec))
            if joined.startswith(".."):
                return Resolution("unresolved", reason="specifier escapes the repository root")
            hit = self._probe("" if joined == "." else joined)
            if hit:
                return Resolution("local", target=hit)
            return Resolution("unresolved", reason="no file in the snapshot matches this relative import")

        alias = self._alias_for(importer)
        if alias:
            for pattern, targets in alias.paths.items():
                if pattern.count("*") > 1:
                    continue
                if "*" in pattern:
                    prefix, suffix = pattern.split("*")
                    if not (
                        spec.startswith(prefix)
                        and spec.endswith(suffix)
                        and len(spec) >= len(prefix) + len(suffix)
                    ):
                        continue
                    star = spec[len(prefix) : len(spec) - len(suffix) if suffix else None]
                elif spec == pattern:
                    star = ""
                else:
                    continue
                base = alias.base_url if alias.base_url is not None else alias.config_dir
                for target in targets:
                    candidate = _join(base, target.replace("*", star, 1))
                    hit = self._probe(candidate)
                    if hit:
                        return Resolution("local", target=hit)
                return Resolution(
                    "unresolved", reason=f"path alias '{pattern}' matched but no file was found"
                )
            if alias.base_url is not None:
                hit = self._probe(_join(alias.base_url, spec))
                if hit:
                    return Resolution("local", target=hit)
        return Resolution("external", target=package_name(spec))
