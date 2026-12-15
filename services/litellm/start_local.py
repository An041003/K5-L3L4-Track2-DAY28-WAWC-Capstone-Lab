"""Run the same local models and MCP servers with LiteLLM on Windows."""

import os
from pathlib import Path

import yaml
from dotenv import dotenv_values


class WindowsProcessChecks:
    """Keep POSIX signal-zero probes from sending CTRL_C_EVENT on Windows."""

    def __getattr__(self, name):
        return getattr(os, name)

    @staticmethod
    def kill(pid, sig):
        if sig != 0:
            return os.kill(pid, sig)
        import psutil

        if not psutil.pid_exists(pid):
            raise ProcessLookupError(pid)


def main():
    work = Path(".work")
    cfg = yaml.safe_load(Path(__file__).with_name("config.yaml").read_text())
    # The Windows setup prepares the disposable DB with Prisma before boot.
    cfg["general_settings"]["disable_prisma_schema_update"] = True
    for server, port in {"data": 28112, "knowledge": 28113, "actions": 28114}.items():
        cfg["mcp_servers"][server]["url"] = f"http://127.0.0.1:{port}/mcp"
    embed_url = os.getenv("EMBED_URL", "http://127.0.0.1:28109/v1")
    for model in cfg["model_list"]:
        if model["model_name"] == "embed":
            model["litellm_params"]["api_base"] = embed_url
    if not os.getenv("LANGFUSE_PUBLIC_KEY"):
        cfg["litellm_settings"]["callbacks"].remove("langfuse_otel")
    env = dotenv_values(work / "agent.env")
    os.environ.update(
        LLM_MODEL=os.getenv(
            "LLM_MODEL", env.get("LLM_MODEL", "openai/qwen3:4b-instruct-2507-q4_K_M")
        ),
        LLM_API_BASE="http://127.0.0.1:11434/v1",
        LLM_API_KEY="ollama",
        LITELLM_LOCAL_MODEL_COST_MAP="True",
        LITELLM_TELEMETRY="False",
        LITELLM_MASTER_KEY=env["LITELLM_MASTER_KEY"],
        DATABASE_URL=f"postgresql://litellm:{env['LITELLM_DB_PASSWORD']}@127.0.0.1:25432/litellm",
    )
    path = work / "litellm-local.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf8")
    from litellm.proxy.proxy_cli import run_server

    if os.name == "nt":
        from litellm.proxy import prometheus_cleanup, utils

        # Scope the compatibility fix to LiteLLM's two process monitors.
        utils.os = prometheus_cleanup.os = WindowsProcessChecks()
    run_server(args=["--config", str(path), "--host", "127.0.0.1", "--port", "28108"])


if __name__ == "__main__":
    main()
