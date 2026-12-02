"""Shared staging options for Python Lambda source directories."""

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Sequence

import aws_cdk as cdk
import jsii
from aws_cdk import aws_lambda as lambda_


PYTHON_CACHE_EXCLUDES = (
    "__pycache__",
    "**/__pycache__",
    "**/__pycache__/**",
    "*.pyc",
    "**/*.pyc",
    "*.pyo",
    "**/*.pyo",
)


def python_lambda_code(
    directory: Path | str,
    *,
    requirements: Sequence[str] = (),
    shared: Sequence[Path | str] = (),
) -> lambda_.Code:
    """Create a Lambda asset without interpreter-generated cache files."""
    if requirements or shared:
        source = Path(directory)
        shared_dirs = tuple(Path(path) for path in shared)
        return lambda_.Code.from_asset(
            str(directory),
            exclude=list(PYTHON_CACHE_EXCLUDES),
            bundling=cdk.BundlingOptions(
                image=lambda_.Runtime.PYTHON_3_12.bundling_image,
                command=["bash", "-c", "exit 1"],  # Local bundling must succeed.
                local=_LocalBundling(source, tuple(requirements), shared_dirs),
            ),
            asset_hash_type=cdk.AssetHashType.CUSTOM,
            asset_hash=_source_hash(source, requirements, shared_dirs),
        )
    # Keep this path unchanged: other Lambdas must retain their asset hashes.
    return lambda_.Code.from_asset(
        str(directory),
        exclude=list(PYTHON_CACHE_EXCLUDES),
    )


def _source_hash(directory: Path, requirements: Sequence[str], shared: Sequence[Path]) -> str:
    """Hash only bundle inputs, independent of their absolute paths and caches."""
    inputs = []
    for index, root in enumerate((directory, *shared)):
        for path in sorted(root.rglob("*")):
            relative = path.relative_to(root)
            if not path.is_file() or "__pycache__" in relative.parts or path.suffix in (".pyc", ".pyo"):
                continue
            inputs.append((index, relative.as_posix(), hashlib.sha256(path.read_bytes()).hexdigest()))
    return hashlib.sha256(json.dumps({
        "target": "python3.12-manylinux2014_aarch64",
        "requirements": list(requirements),
        "files": inputs,
    }, sort_keys=True).encode()).hexdigest()


@jsii.implements(cdk.ILocalBundling)
class _LocalBundling:
    """Copy source and shared modules, then install Python 3.12 ARM64 wheels."""

    def __init__(self, directory: Path, requirements: tuple[str, ...], shared: tuple[Path, ...]) -> None:
        self.directory = directory
        self.requirements = requirements
        self.shared = shared

    def try_bundle(self, output_dir: str, options: cdk.BundlingOptions) -> bool:
        out = Path(output_dir)
        for directory in (self.directory, *self.shared):
            shutil.copytree(
                directory, out, dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
            )
        if self.requirements:
            subprocess.run(
                [
                    sys.executable, "-m", "pip", "install",
                    "--quiet", "--no-compile", "--upgrade",
                    "--target", str(out),
                    "--platform", "manylinux2014_aarch64",
                    "--implementation", "cp",
                    "--python-version", "3.12",
                    "--only-binary=:all:",
                    *self.requirements,
                ],
                check=True,
            )
        return True
