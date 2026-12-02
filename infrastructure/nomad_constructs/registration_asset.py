"""Bundle the registration driver for the Lambda's Linux ARM64 runtime."""
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

import aws_cdk as cdk
import jsii
from aws_cdk import aws_lambda as lambda_

ROOT = Path(__file__).resolve().parents[1] / "functions" / "registration"
REQUIREMENTS = ("psycopg[binary]>=3.2,<4", "typing_extensions>=4.6")

@jsii.implements(cdk.ILocalBundling)
class Bundler:
    def try_bundle(self, output_dir, options):
        for path in ROOT.iterdir():
            if path.is_file():
                shutil.copy2(path, output_dir)
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--no-compile",
                        "--target", output_dir, "--platform", "manylinux2014_aarch64",
                        "--implementation", "cp", "--python-version", "3.12",
                        "--only-binary=:all:", *REQUIREMENTS], check=True)
        return True


def registration_code():
    digest = hashlib.sha256()
    for path in sorted(ROOT.iterdir()):
        if path.is_file():
            digest.update(path.name.encode())
            digest.update(path.read_bytes())
    digest.update("\n".join(REQUIREMENTS).encode())
    return lambda_.Code.from_asset(str(ROOT), asset_hash_type=cdk.AssetHashType.CUSTOM,
        asset_hash=digest.hexdigest(), bundling=cdk.BundlingOptions(
            image=lambda_.Runtime.PYTHON_3_12.bundling_image,
            command=["bash", "-c", "exit 1"], local=Bundler()))
