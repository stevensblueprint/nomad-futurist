import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import aws_cdk as cdk
from aws_cdk import assertions
from aws_cdk import aws_s3_assets as s3_assets
from aws_cdk import aws_lambda as lambda_

from nomad_constructs.lambda_asset import PYTHON_CACHE_EXCLUDES, python_lambda_code


class PythonLambdaAssetTest(unittest.TestCase):
    def test_no_requirements_path_keeps_the_exact_original_asset_options(self):
        with patch.object(lambda_.Code, "from_asset") as from_asset:
            python_lambda_code(Path("function"))
        from_asset.assert_called_once_with("function", exclude=list(PYTHON_CACHE_EXCLUDES))

    def test_no_requirements_path_keeps_the_original_asset_key_and_bytes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "function"
            source.mkdir()
            expected = b"def handler(event, context): return {}\n"
            (source / "main.py").write_bytes(expected)
            (source / "ignore.pyc").write_bytes(b"cache")
            app = cdk.App(outdir=str(root / "out"))
            stack = cdk.Stack(app, "AssetTest")
            original = lambda_.Function(
                stack, "Original", runtime=lambda_.Runtime.PYTHON_3_12,
                handler="main.handler",
                code=lambda_.Code.from_asset(str(source), exclude=list(PYTHON_CACHE_EXCLUDES)),
            )
            current = lambda_.Function(
                stack, "Current", runtime=lambda_.Runtime.PYTHON_3_12,
                handler="main.handler", code=python_lambda_code(source),
            )
            template = assertions.Template.from_stack(stack).to_json()["Resources"]
            self.assertEqual(
                template[stack.get_logical_id(original.node.default_child)]["Properties"]["Code"],
                template[stack.get_logical_id(current.node.default_child)]["Properties"]["Code"],
            )
            staged = list((root / "out").glob("asset.*"))
            self.assertEqual(1, len(staged))
            self.assertEqual(["main.py"], [p.name for p in staged[0].iterdir()])
            self.assertEqual(expected, (staged[0] / "main.py").read_bytes())

    @staticmethod
    def bundled_options(source, *, requirements=("psycopg[binary]>=3.2,<4", "typing_extensions>=4.6"), shared=()):
        with patch.object(lambda_.Code, "from_asset") as from_asset:
            python_lambda_code(source, requirements=requirements, shared=shared)
        return from_asset.call_args.kwargs

    def test_local_bundle_copies_source_and_shared_contents_and_installs_arm64_wheels(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source, shared, out = root / "function", root / "shared", root / "out"
            for directory in (source, shared, out):
                directory.mkdir()
            (source / "main.py").write_bytes(b"handler")
            (shared / "db.py").write_bytes(b"shared helper")
            (shared / "rds-global-bundle.crt").write_bytes(b"certificate")
            (shared / "__pycache__").mkdir()
            (shared / "__pycache__" / "db.pyc").write_bytes(b"cache")
            (source / "main.pyo").write_bytes(b"cache")
            options = self.bundled_options(source, shared=[shared])
            bundling = options["bundling"]
            with patch("subprocess.run") as run:
                self.assertTrue(bundling.local.try_bundle(str(out), bundling))
            self.assertEqual(b"handler", (out / "main.py").read_bytes())
            self.assertEqual(b"shared helper", (out / "db.py").read_bytes())
            self.assertEqual(b"certificate", (out / "rds-global-bundle.crt").read_bytes())
            self.assertEqual({"main.py", "db.py", "rds-global-bundle.crt"}, {p.name for p in out.iterdir()})
            args = run.call_args.args[0]
            self.assertEqual(["-m", "pip", "install"], args[1:4])
            self.assertEqual("manylinux2014_aarch64", args[args.index("--platform") + 1])
            self.assertEqual("3.12", args[args.index("--python-version") + 1])
            self.assertEqual("cp", args[args.index("--implementation") + 1])
            self.assertIn("--only-binary=:all:", args)
            self.assertIn("--no-compile", args)
            self.assertIn("psycopg[binary]>=3.2,<4", args)
            self.assertIn("typing_extensions>=4.6", args)
            self.assertEqual(str(out), args[args.index("--target") + 1])
            self.assertTrue(run.call_args.kwargs["check"])

    def test_cdk_stages_the_local_bundle_without_network_or_docker(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source, shared = root / "function", root / "shared"
            source.mkdir()
            shared.mkdir()
            (source / "main.py").write_bytes(b"handler")
            (shared / "db.py").write_bytes(b"helper")
            app = cdk.App(outdir=str(root / "out"))
            stack = cdk.Stack(app, "BundledAssetTest")
            with patch("subprocess.run") as run:
                lambda_.Function(
                    stack, "Function", runtime=lambda_.Runtime.PYTHON_3_12,
                    architecture=lambda_.Architecture.ARM_64, handler="main.handler",
                    code=python_lambda_code(source, requirements=("test-dependency==1",), shared=[shared]),
                )
                assertions.Template.from_stack(stack)
            run.assert_called_once()
            staged = list((root / "out").glob("asset.*"))
            self.assertEqual(1, len(staged))
            self.assertEqual(b"handler", (staged[0] / "main.py").read_bytes())
            self.assertEqual(b"helper", (staged[0] / "db.py").read_bytes())

    def test_bundle_hash_tracks_source_shared_files_and_requirements_not_cache_or_location(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source, shared = root / "function", root / "shared"
            source.mkdir()
            shared.mkdir()
            (source / "main.py").write_bytes(b"handler")
            (shared / "db.py").write_bytes(b"helper")
            first = self.bundled_options(source, shared=[shared])
            self.assertEqual(cdk.AssetHashType.CUSTOM, first["asset_hash_type"])
            original_hash = first["asset_hash"]
            (source / "module.pyc").write_bytes(b"cache")
            (shared / "__pycache__").mkdir()
            (shared / "__pycache__" / "db.pyc").write_bytes(b"cache")
            self.assertEqual(original_hash, self.bundled_options(source, shared=[shared])["asset_hash"])
            (source / "main.py").write_bytes(b"updated handler")
            self.assertNotEqual(original_hash, self.bundled_options(source, shared=[shared])["asset_hash"])
            (source / "main.py").write_bytes(b"handler")
            (shared / "db.py").write_bytes(b"updated helper")
            self.assertNotEqual(original_hash, self.bundled_options(source, shared=[shared])["asset_hash"])
            (shared / "db.py").write_bytes(b"helper")
            self.assertNotEqual(original_hash, self.bundled_options(source, requirements=("different>=1",), shared=[shared])["asset_hash"])
            moved = root / "other-function"
            moved.mkdir()
            (moved / "main.py").write_bytes(b"handler")
            self.assertEqual(original_hash, self.bundled_options(moved, shared=[shared])["asset_hash"])

    def test_shared_modules_are_bundled_even_without_requirements(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source, shared, out = (Path(temp_dir) / name for name in ("source", "shared", "out"))
            for directory in (source, shared, out):
                directory.mkdir()
            (shared / "db.py").write_bytes(b"helper")
            options = self.bundled_options(source, requirements=(), shared=[shared])
            with patch("subprocess.run") as run:
                self.assertTrue(options["bundling"].local.try_bundle(str(out), options["bundling"]))
            run.assert_not_called()
            self.assertEqual(b"helper", (out / "db.py").read_bytes())

    def test_python_cache_changes_do_not_change_lambda_asset_key(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "function"
            cache = source / "package" / "__pycache__"
            cache.mkdir(parents=True)
            (source / "main.py").write_text("def handler(event, context): return {}\n")
            (cache / "module.cpython-314.pyc").write_bytes(b"first generated bytecode")
            (source / "module.pyc").write_bytes(b"first loose bytecode")
            (source / "module.pyo").write_bytes(b"first optimized bytecode")

            first_key = self.asset_key(root / "app-first", source)

            (cache / "module.cpython-314.pyc").write_bytes(b"changed generated bytecode")
            (source / "module.pyc").write_bytes(b"changed loose bytecode")
            (source / "module.pyo").write_bytes(b"changed optimized bytecode")
            second_key = self.asset_key(root / "app-second", source)

            self.assertEqual(first_key, second_key)

    @staticmethod
    def asset_key(outdir: Path, source: Path) -> str:
        app = cdk.App(outdir=str(outdir))
        stack = cdk.Stack(app, "AssetTestStack")
        asset = s3_assets.Asset(
            stack,
            "FunctionAsset",
            path=str(source),
            exclude=list(PYTHON_CACHE_EXCLUDES),
        )
        return asset.s3_object_key


if __name__ == "__main__":
    unittest.main()
