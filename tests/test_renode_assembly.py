# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""tools/pp_renode/assembly.py without Renode: the cache key, where a DLL
is found, and when a session falls back to the sources."""

from pathlib import Path

from tools.pp_renode import assembly
from tools.pp_renode.platform import MODELS


def _renode(tmp: Path, infra: bytes = b"infra") -> Path:
    (tmp / "Infrastructure.dll").write_bytes(infra)
    (tmp / "Renode.dll").write_bytes(b"renode")
    exe = tmp / "renode.exe"
    exe.write_bytes(b"exe")
    return exe


def test_every_model_is_compiled():
    names = [p.name for p in assembly.sources()]
    assert names == sorted(p.name for p in MODELS.glob("*.cs"))
    assert "PP_RegBlock.cs" in names


def test_the_key_follows_the_sources_and_renode(tmp_path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.mkdir()
    b.mkdir()
    ra, rb = _renode(a), _renode(b, b"another build")
    src = tmp_path / "PP_X.cs"
    src.write_text("class X {}")
    k = assembly.key(ra, [src])
    assert k == assembly.key(ra, [src])
    assert k != assembly.key(rb, [src])            # another Renode
    src.write_text("class X { }")
    assert k != assembly.key(ra, [src])            # an edited model


def test_a_dll_is_found_in_the_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("PP_RENODE_MODELS_CACHE", str(tmp_path / "cache"))
    exe = _renode(tmp_path)
    assert assembly.find(exe) is None
    (tmp_path / "cache").mkdir()
    dll = tmp_path / "cache" / f"{assembly.key(exe)}.dll"
    dll.write_bytes(b"MZ")
    assert assembly.find(exe) == dll
    lines, used = assembly.prelude(assembly.sources()[:2], tmp_path, exe)
    assert used == dll and len(lines) == 1
    loader = tmp_path / "pp_models.py"
    assert lines[0].startswith("include @") and loader.is_file()
    assert dll.as_posix() in loader.read_text()


def test_the_sources_when_asked_or_not_ours(tmp_path, monkeypatch):
    monkeypatch.setenv("PP_RENODE_MODELS_CACHE", str(tmp_path / "cache"))
    exe = _renode(tmp_path)
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / f"{assembly.key(exe)}.dll").write_bytes(b"MZ")
    models = assembly.sources()[:3]
    monkeypatch.setenv("PP_RENODE_MODELS", "source")
    lines, used = assembly.prelude(models, tmp_path, exe)
    assert used is None and len(lines) == 3
    assert all(line.startswith("include @") and line.endswith(".cs")
               for line in lines)
    monkeypatch.delenv("PP_RENODE_MODELS")
    other = tmp_path / "PP_Elsewhere.cs"
    other.write_text("")
    lines, used = assembly.prelude([*models, other], tmp_path, exe)
    assert used is None and len(lines) == 4


def test_a_build_that_fails_falls_back(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PP_RENODE_MODELS_CACHE", str(tmp_path / "cache"))
    exe = _renode(tmp_path)

    def broken(renode=None, out=None):
        raise assembly.BuildError("error CS1002: ; expected")
    monkeypatch.setattr(assembly, "build", broken)
    lines, used = assembly.prelude(assembly.sources()[:1], tmp_path, exe)
    assert used is None and lines[0].endswith(".cs")
    assert "CS1002" in capsys.readouterr().err
    assert not list((tmp_path / "cache").glob("*.lock"))


def test_the_shared_renode_is_its_threads_only():
    """host.shared(): run() and monitor() on the thread that opened it use
    it; another thread's (check.py's pool) get their own Renode, never the
    same monitor at once. Nothing starts until a use."""
    import threading
    from tools.pp_renode import host
    seen = []
    with host.shared() as h:
        assert host.current() is h and h.proc is None
        t = threading.Thread(target=lambda: seen.append(host.current()))
        t.start()
        t.join()
    assert seen == [None] and host.current() is None
