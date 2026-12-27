"""Standalone stdio entry point. No web app, environment file or persistent state."""
import asyncio
import json
import logging
import os
import sys

os.environ.update(PYTHON_DOTENV_DISABLED="1", HF_HUB_OFFLINE="1",
                  ANONYMIZED_TELEMETRY="False", OTEL_SDK_DISABLED="true")
os.environ.pop("DEEPSEEK_API_KEY", None)
sys.dont_write_bytecode = True
# Transport/validation exceptions can contain the original JSON. Log fixed codes only.
class SafeFormatter(logging.Formatter):
    def format(self, record):
        return "mcp: request_error"


handler = logging.StreamHandler(sys.stderr)
handler.setFormatter(SafeFormatter())
logging.basicConfig(handlers=[handler], force=True, level=logging.ERROR)

from mcp import MCPError, types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from mcp_tools import TOOLS, execute

READ_ONLY = types.ToolAnnotations(readOnlyHint=True, openWorldHint=False,
                                  destructiveHint=False, idempotentHint=True)


async def list_tools(ctx, params):
    return types.ListToolsResult(tools=[
        types.Tool(name=name, description=tool.description, annotations=READ_ONLY,
                   inputSchema=tool.inputs.model_json_schema(),
                   outputSchema=tool.outputs.model_json_schema(mode="serialization"))
        for name, tool in TOOLS.items()
    ])


async def call_tool(ctx, params):
    if params.name not in TOOLS:
        raise MCPError(code=types.INVALID_PARAMS, message="unknown_tool")
    result = execute(params.name, params.arguments)
    text = json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return types.CallToolResult(isError="code" in result, structuredContent=result,
                                content=[types.TextContent(text=text)])


async def main():
    server = Server("fastapi-422", version="3.1", on_list_tools=list_tools, on_call_tool=call_tool)
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except Exception:
        sys.exit("mcp: server_error")
