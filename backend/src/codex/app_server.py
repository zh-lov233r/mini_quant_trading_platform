"""Small newline JSON-RPC client for the installed official Codex App Server."""
import asyncio
import json
import os
from pathlib import Path
import shutil

# This profile never loads a user's repository instructions, plugins or API-key provider.
FEATURES_OFF = ("shell_tool", "unified_exec", "apps", "plugins", "multi_agent", "goals",
    "hooks", "memories", "skill_mcp_dependency_install", "apply_patch_freeform")


def profile_home():
    return Path(os.environ.get("QUANT_CODEX_HOME", str(Path.home() / "Library/Application Support/Quant/codex"))).resolve()


def safe_environment(home):
    allowed = ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "PATH", "HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL", "SSL_CERT_FILE", "SSL_CERT_DIR", "DATABASE_URL")
    return {**{k: os.environ[k] for k in allowed if k in os.environ}, "CODEX_HOME": str(home)}


def profile_config():
    return {"forced_login_method": "chatgpt", "cli_auth_credentials_store": "file",
        "model_provider": "openai", "sandbox_mode": "read-only", "approval_policy": "never",
        "web_search": "disabled", "features": {**{key: False for key in FEATURES_OFF}, "code_mode": {"enabled": False}},
        "project_doc_max_bytes": 0, "mcp_servers": {}}


class RpcError(RuntimeError):
    pass


class AppServer:
    def __init__(self, home=None, *, database_access=True):
        self.home = Path(home) if home else profile_home()
        self.database_access = database_access
        self.process = None; self.reader_task = None
        self.pending = {}; self.serial = 0; self.events = asyncio.Queue(maxsize=10000)

    async def start(self):
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.home.chmod(0o700)
        self.cwd = self.home / "workspace"; self.cwd.mkdir(exist_ok=True, mode=0o700)
        binary = os.environ.get("QUANT_CODEX_BINARY") or shutil.which("codex") or "/Applications/ChatGPT.app/Contents/Resources/codex"
        args = [binary, "app-server", "--listen", "stdio://"]
        config = profile_config()
        for key, value in config.items():
            if isinstance(value, dict):
                # Inline TOML tables are not JSON objects; flatten config overrides.
                for nested, item in value.items():
                    if isinstance(item, dict):
                        for child, flag in item.items(): args += ["-c", f"{key}.{nested}.{child}={json.dumps(flag)}"]
                    else: args += ["-c", f"{key}.{nested}={json.dumps(item)}"]
            else: args += ["-c", f"{key}={json.dumps(value)}"]
        env = safe_environment(self.home)
        if not self.database_access:
            env.pop("DATABASE_URL", None)
        self.process = await asyncio.create_subprocess_exec(*args, cwd=self.cwd, env=env,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=4 * 1024 * 1024)
        self.reader_task = asyncio.create_task(self._read())
        await self.request("initialize", {"clientInfo": {"name": "quant_research", "title": "Quant Research", "version": "1.0"}, "capabilities": {"experimentalApi": False}})
        await self.send({"method": "initialized"})

    async def send(self, value):
        self.process.stdin.write((json.dumps(value, ensure_ascii=False) + "\n").encode())
        await self.process.stdin.drain()

    async def request(self, method, params=None, timeout=30):
        self.serial += 1; identity = self.serial
        future = asyncio.get_running_loop().create_future(); self.pending[identity] = future
        try:
            await self.send({"id": identity, "method": method, "params": params or {}})
            return await asyncio.wait_for(future, timeout)
        finally:
            self.pending.pop(identity, None)

    async def _read(self):
        try:
            while line := await self.process.stdout.readline():
                item = json.loads(line)
                if "id" in item and "method" not in item:
                    future = self.pending.get(item["id"])
                    if future and not future.done():
                        if "error" in item: future.set_exception(RpcError(str(item["error"].get("message", "Codex RPC failed"))[:500]))
                        else: future.set_result(item.get("result", {}))
                elif "id" in item:
                    # No command, filesystem, permission, elicitation or credential-forwarding authority.
                    await self.send({"id": item["id"], "error": {"code": -32601, "message": "This capability is disabled in Quant research"}})
                    await self.events.put({"method": "quant/denied", "params": {"method": item.get("method")}})
                else:
                    await self.events.put(item)
        except (ValueError, ConnectionError, asyncio.LimitOverrunError) as exc:
            await self.events.put({"method": "quant/protocolError", "params": {"type": type(exc).__name__}})
        finally:
            for future in self.pending.values():
                if not future.done(): future.set_exception(RpcError("Codex App Server disconnected"))
            await self.events.put({"method": "quant/disconnected", "params": {}})

    async def models(self):
        result = []; cursor = None; seen = set()
        while True:
            page = await self.request("model/list", {"limit": 50, "includeHidden": False, **({"cursor": cursor} if cursor else {})})
            fields = ("id", "model", "displayName", "isDefault", "defaultReasoningEffort", "supportedReasoningEfforts")
            result.extend({**{key: item[key] for key in fields}, 'inputModalities': item.get('inputModalities')} for item in page["data"]); cursor = page.get("nextCursor")
            if not cursor: return result
            if cursor in seen or len(result) > 1000: raise RpcError("Invalid model pagination")
            seen.add(cursor)

    async def close(self):
        if self.process and self.process.returncode is None:
            self.process.stdin.close()
            try: await asyncio.wait_for(self.process.wait(), 5)
            except TimeoutError:
                self.process.terminate()
                try: await asyncio.wait_for(self.process.wait(), 5)
                except TimeoutError:
                    self.process.kill(); await self.process.wait()
        if self.reader_task:
            self.reader_task.cancel()
            await asyncio.gather(self.reader_task, return_exceptions=True)
