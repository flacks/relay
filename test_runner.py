"""Check the native runner's input boundaries using disposable paths."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from testsupport import isolated_build as build
from testsupport import parcel


# Low-level probes are confined to the suite. Board checks only request
# complete reports and have no reason to fetch raw program output.
def namespace(config, *, compile_stage):
    return build._runner(
        config, "inspect", target="compiler" if compile_stage else "runtime"
    )["prefix"]


def _status(result):
    return result["status"], result["stdout"], result["stderr"]


def compile_fixture(config, src, dest, target="folio"):
    return _status(
        build._runner(config, "build", target=target, source=str(src), dest=str(dest))
    )


def execute(config, program, *args, payload=b"", timeout_ms=4000):
    if len(payload) > 4096:
        raise ValueError("Engine input too large.")
    return _status(
        build._runner(
            config,
            "case",
            program=str(program),
            args=list(map(str, args)),
            input=payload.decode(),
            timeout=timeout_ms,
        )
    )


@unittest.skipUnless(os.environ.get("RELAY_BUILD_TOOLS"), "No Blood build manifest")
class Runner(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.config = build.configuration()
        self.src = self.root / "source"
        self.dest = self.root / "out"
        self.src.mkdir()
        self.dest.mkdir()

    def test_invalid_tools_fail_before_either_stage(self):
        tools = json.loads(self.config.read_text())
        path = self.root / "tools.json"
        path.write_text(json.dumps(tools))
        for compiler in (True, False):
            prefix = namespace(path, compile_stage=compiler)
            self.assertIn("--disable-userns", prefix)
            self.assertIn("--unshare-net", prefix)
        path.write_text("{}")
        with self.assertRaises(ValueError):
            namespace(path, compile_stage=False)
        bwrap = Path(tools["bwrap"])
        for change in (
            {"prlimit": "/bin/true"},
            {"bwrap": str(bwrap.parent / ".." / "bin" / "bwrap")},
            {"compile": []},
            {"compile": [*tools["compile"], "/nix/store"]},
            {"compile": [*tools["compile"], "/nix/store/" + "0" * 32 + "-missing"]},
            {"runtime": []},
            {"runtime": tools["compile"]},
            {"blood": tools["shell"]},
        ):
            path.write_text(json.dumps({**tools, **change}))
            for compiler in (True, False):
                with (
                    self.subTest(field=next(iter(change)), compiler=compiler),
                    self.assertRaises(ValueError),
                ):
                    namespace(path, compile_stage=compiler)

    def test_linked_parent_of_parcel_sources(self):
        for name, body in {**parcel.SOURCES, **parcel.FIXED}.items():
            path = self.src / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(body)
        real = self.root / "external"
        (self.src / "src").rename(real)
        (self.src / "src").symlink_to(real, target_is_directory=True)
        with self.assertRaises(ValueError):
            compile_fixture(self.config, self.src, self.dest, "parcel")
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_linked_file_and_nonempty_output(self):
        for name, body in {build.FILE: build.INITIAL, **build.FIXED}.items():
            (self.src / name).write_text(body)
        output = self.dest / "folio"
        output.write_bytes(b"previous")
        with self.assertRaises(ValueError):
            compile_fixture(self.config, self.src, self.dest)
        self.assertEqual(output.read_bytes(), b"previous")
        output.unlink()
        source = self.src / build.FILE
        real = source.rename(self.root / build.FILE)
        source.symlink_to(real)
        with self.assertRaises(ValueError):
            compile_fixture(self.config, self.src, self.dest)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_unexpected_or_linked_program(self):
        program = self.root / "unexpected"
        program.write_bytes(b"fixture")
        program.chmod(0o700)
        alias = self.dest / "folio"
        alias.symlink_to(program)
        for path in (program, alias):
            with self.subTest(path=path), self.assertRaises(ValueError):
                execute(self.config, path, 0)
        alias.unlink()
        alias.hardlink_to(program)
        with self.assertRaises(ValueError):
            execute(self.config, alias, 0)

    def test_real_runtime_limits_and_late_reply(self):
        # Use an actual generated program, including the full stdin pipe.
        (self.src / build.FILE).write_text(build.INITIAL)
        (self.src / "package.blood").write_text(build.FIXED["package.blood"])
        (self.src / "main.blood").write_text(r"""namespace folio
pub fn main() needs { std.sys.Stdio, std.sys.Env } fails { std.sys.IoError } {
    let mode = std.os.args()[0]
    if mode == "3" {
        std.sys.Stdio.write_out([91u8,34u8,255u8,34u8,93u8])?
        return
    }
    let data = std.sys.Stdio.read_all_bytes(4096)?
    std.sys.Stdio.write_out(data.view_of())?
    if mode == "1" { std.sys.Stdio.write_out("x")? }
    if mode == "2" { std.sys.Stdio.write_err_bytes("warning")? }
    if mode == "4" { loop { std.sys.Stdio.write_out("")? } }
    if mode == "5" {
        std.sys.Stdio.write_err_bytes(data.view_of())?
        std.sys.Stdio.write_err_bytes("x")?
    }
}
""")
        rc, out, err = compile_fixture(self.config, self.src, self.dest)
        self.assertEqual(rc, 0, out + err)
        prog = self.dest / "folio"
        content = b"[]".ljust(4096)

        def run(mode, **kwargs):
            return execute(self.config, prog, mode, payload=content, **kwargs)

        self.assertEqual(run(0), (0, content.decode(), ""))
        for mode in (1, 3):
            code, reply, _ = run(mode)
            self.assertEqual(code, 0)
            with self.assertRaises(ValueError):
                json.loads(reply)
        self.assertEqual(run(2), (0, content.decode(), "warning"))
        self.assertEqual(run(5), (0, content.decode(), "Invalid engine output."))
        self.assertEqual(run(4, timeout_ms=250), (-1, "", "Time limit reached."))
        self.assertEqual(run(0), (0, content.decode(), ""))
        with self.assertRaises(ValueError):
            build._runner(
                self.config, "case", program=str(prog), args=["0"], input="é" * 2049
            )
