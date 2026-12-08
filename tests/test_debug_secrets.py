"""
The '--debug' trace never holds a credential: the configured key and
secret, a secret-named variable's value, or the keys inside an inline rclone
remote. Most commands run as a user would run them, in a subprocess with a
configuration of the test's own, their stdout and stderr both searched,
against a local server that refuses every request, so a failure's traceback
is traced too. 'yd resource export', whose trace matters where the Platform
answers (a Keyring read, its Credentials), runs in process against the fake
Platform (resource_plan_platform.py), its stderr, where the trace goes,
searched. No test reaches the real Platform.
"""

import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from yellowdog_client.model import Keyring, KeyringCredential

from tests.resource_plan_platform import platform  # noqa: F401 (the fixture)
from yellowdog_cli.utils.context import RunContext
from yellowdog_cli.utils.debug_log import set_debug_logging
from yellowdog_cli.utils.entity_names import ET_CREDENTIALS, RN_KEYRING
from yellowdog_cli.utils.resource_export import ExportOptions, export_resources

KEY = "KEY-4f9c2a7e1b"
SECRET = "SECRET-8d3e6b0f5a"
TOKEN = "TOKEN-2c7a9e4d1f"
REMOTE_KEY = "REMOTE-KEY-6b1d8f3a9c"
REMOTE_SECRET = "REMOTE-SECRET-0e5c2a7d4b"
CREDENTIALS = (KEY, SECRET, TOKEN, REMOTE_KEY, REMOTE_SECRET)

CONFIG = f"""
[common]
namespace = "image-processing"
tag = "render"

[common.variables]
api_token = "{TOKEN}"

[dataClient]
remote = ":s3,provider=Other,access_key_id={REMOTE_KEY},secret_access_key={REMOTE_SECRET}:"
bucket = "renders"

[workRequirement]
taskType = "bash"
arguments = ["-c", "echo {{{{api_token}}}}"]
taskCount = 2
"""


class _Refusing(BaseHTTPRequestHandler):
    def _refuse(self) -> None:
        self.send_response(401)
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_GET = do_POST = do_PUT = do_DELETE = _refuse

    def log_message(self, format, *args) -> None:
        pass


@pytest.fixture(scope="module")
def platform_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Refusing)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def _run(args: list[str], tmp_path, url: str) -> subprocess.CompletedProcess:
    (tmp_path / "config.toml").write_text(CONFIG, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("YD_")}
    env.update({"YD_KEY": KEY, "YD_SECRET": SECRET, "YD_URL": url})
    return subprocess.run(
        [sys.executable, "-m", "yellowdog_cli.yd", *args, "--debug"],
        capture_output=True,
        encoding="utf-8",
        env=env,
        cwd=tmp_path,
        timeout=120,
    )


@pytest.mark.parametrize(
    "args",
    [
        ["workrequirement", "submit", "--dry-run"],
        ["workrequirement", "submit", "--dry-run", "--json"],
        ["workerpool", "list"],  # refused: the failure's traceback is traced
        ["variables"],
        ["variables", "api_token"],
        # Offline: its other checks reach PyPI and the remote's bucket
        ["doctor", "--offline"],
        # Its own request, which carries the key and secret in its headers
        # (the '-n' path; without one, the SDK's application details first)
        ["usage", "--namespace", "image-processing", "--refresh"],
        ["usage", "--refresh"],
    ],
    ids=lambda args: " ".join(args),
)
def test_no_credential_is_traced(args, tmp_path, platform_url):
    result = _run(args, tmp_path, platform_url)
    trace = result.stderr
    # yd doctor loads the configuration with its output captured, so its
    # preamble is not traced
    if args[0] != "doctor":
        assert "DEBUG : " in trace, trace
    for credential in CREDENTIALS:
        # The dry run prints the Task's arguments, which hold the token by
        # design: only the trace is held to it
        assert credential not in trace, credential
    # yd doctor shows the key by design, and withholds the secret
    for credential in (SECRET, REMOTE_KEY, REMOTE_SECRET):
        assert credential not in result.stdout, credential


def test_a_request_is_traced(tmp_path, platform_url):
    result = _run(["workerpool", "list"], tmp_path, platform_url)
    assert result.returncode == 4  # the refusal's own exit code
    assert '"GET /workerPools/' in result.stderr
    assert "Traceback (most recent call last):" in result.stderr


# The secrets in the corpus's Credentials, each a dummy
CORPUS_SECRETS = (
    "dummyDummyDummyDummyDummyDummyDummyDummy",
    "dummy-session-token",
    "yd-dummy-external-id",
    "dummy-client-key",
    "dummy-admin-password",
    "dummy-account-key",
    '"project_id": "yd-dummy"',
    "-----BEGIN PRIVATE KEY-----",
    "dummy-passphrase",
)


@pytest.mark.parametrize("corpus_file", ["credentials", "applications"])
def test_no_credential_is_traced_by_a_resource_plan(
    corpus_file, tmp_path, platform_url
):
    from yellowdog_cli.utils.check_imports import check_jsonnet_import

    try:
        check_jsonnet_import()
    except ImportError as exc:
        pytest.skip(str(exc))
    path = os.path.join(
        os.path.dirname(__file__), "resources", f"{corpus_file}.jsonnet"
    )
    result = _run(
        ["resource", "plan", path, "-v", "run_id=offline"], tmp_path, platform_url
    )
    assert result.returncode == 4, result.stderr  # the refusal's own exit code
    assert "DEBUG : " in result.stderr, result.stderr
    for secret in CREDENTIALS + CORPUS_SECRETS:
        assert secret not in result.stderr, secret
        assert secret not in result.stdout, secret


# What the Keyring summarises its Credential as: none of it may be traced
CREDENTIAL_SUMMARY = "SUMMARY-9a4e1c7b3d"


def test_no_credential_is_traced_by_an_export(
    platform,
    tmp_path,
    capsys,
):
    """
    'yd resource export credentials' under '--debug', in process on the fake
    Platform: the Keyring's credentials are read, and neither their
    summaries nor the configured key and secret reach the trace.
    """
    platform.holding(
        RN_KEYRING,
        Keyring(
            name="render-keys",
            description="Keys",
            credentials=[
                KeyringCredential(
                    name="aws-prod",
                    type="co.yellowdog.platform.model.AwsCredential",
                    description=CREDENTIAL_SUMMARY,
                )
            ],
        ),
    )
    ctx = RunContext(
        SimpleNamespace(),
        SimpleNamespace(namespace="team-a", key=KEY, secret=SECRET),
        platform.client,
    )
    output_file = tmp_path / "export.json"
    set_debug_logging(True)
    try:
        export_resources(
            ctx,
            ExportOptions(
                types=(ET_CREDENTIALS,),
                with_dependencies=True,
                output_file=str(output_file),
            ),
        )
    finally:
        set_debug_logging(False)
    shown = capsys.readouterr()
    platform.client.keyring_client.get_keyring.assert_called()
    assert " : DEBUG : " in shown.err, shown.err
    # Written to the file, as its description, by design
    assert CREDENTIAL_SUMMARY in output_file.read_text(encoding="utf-8")
    for secret in (CREDENTIAL_SUMMARY, KEY, SECRET):
        assert secret not in shown.err, secret


# An Application's key, supplied in its specification to grant it Keyrings
APP_KEY_SECRET = "APP-SECRET-5e2b9d7c1a"


@pytest.mark.parametrize(
    "args",
    [
        ["resource", "create", "--dry-run"],
        ["resource", "create", "--dry-run", "--json"],
        ["resource", "create", "--jsonnet-dry-run"],
        ["resource", "create", "--jsonnet-dry-run", "--json"],
        ["resource", "plan"],
    ],
    ids=lambda args: " ".join(args),
)
@pytest.mark.parametrize("suffix", [".json", ".jsonnet"])
def test_a_supplied_application_key_is_never_shown(
    args, suffix, tmp_path, platform_url
):
    if suffix == ".jsonnet":
        from yellowdog_cli.utils.check_imports import check_jsonnet_import

        try:
            check_jsonnet_import()
        except ImportError as exc:
            pytest.skip(str(exc))
    specification = tmp_path / f"application{suffix}"
    specification.write_text(
        '{"resource": "Application", "name": "render-pipeline",'
        ' "keyrings": ["render-keys"],'
        ' "apiKey": {"id": "ydid:apikey:000000:x",'
        f' "secret": "{APP_KEY_SECRET}"}}}}',
        encoding="utf-8",
    )
    result = _run([*args, str(specification)], tmp_path, platform_url)
    assert "DEBUG : " in result.stderr, result.stderr
    for credential in (*CREDENTIALS, APP_KEY_SECRET):
        assert credential not in result.stderr, credential
        assert credential not in result.stdout, credential
