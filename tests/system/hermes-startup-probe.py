import asyncio
import json
import os
from pathlib import Path
import re
import signal
import ssl
import sys
from urllib.request import urlopen

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import yaml


keys, gateway_env, backend_env = json.loads(Path(sys.argv[1]).read_text())
gateway = sys.argv[3] == "gateway"
expected = gateway_env if gateway else backend_env
assert all(os.environ.get(key) == expected.get(key) for key in keys)
assert os.environ.get("MANAGER_PROBE") == "present"
assert os.environ.get("FILE_PROBE") == "present"
assert ssl.create_default_context().cert_store_stats()["x509_ca"] > 0
if gateway:
    assert "DEEPSEEK_API_KEY" in os.environ
    assert ("HTTP_PROXY" in expected) == (sys.argv[2] == "compat")
    if "HTTP_PROXY" in expected:
        with urlopen("http://gost-fixture.invalid/", timeout=5) as response:
            assert response.read() == b"approved-proxy"


async def use_browser(server):
    if Path("browser-passed").exists():
        return

    async def sample(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\napproved-page")
        await writer.drain()
        writer.close()

    env = {"DEEPSEEK_API_KEY": "fixture", "MATRIX_ACCESS_TOKEN": "fixture", "HOME": os.environ["HOME"]}
    params = StdioServerParameters(command=server["command"], args=server["args"], env=env)
    async with await asyncio.start_server(sample, "127.0.0.1", 0) as site:
        port = site.sockets[0].getsockname()[1]
        url = "http://gost-fixture.invalid/" if sys.argv[2] == "compat" else f"http://127.0.0.1:{port}/"
        async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as session:
            await session.initialize()

            async def call(name, **args):
                result = await session.call_tool("browser_" + name, args)
                assert not result.is_error, result.content[0].text
                return "\n".join(item.text for item in result.content if item.type == "text")

            await call("navigate", url=url)
            assert "approved-" in await call("evaluate", function="() => document.body.innerText")
            await call("evaluate", function="""() => {
                document.body.innerHTML = '<input type="file" aria-label="Attachment">';
            }""")
            snapshot = await call("snapshot")
            target = re.search(r"Attachment.*?\[ref=(\w+)\]", snapshot)
            assert target, snapshot
            await call("click", target=target[1])
            attachment = Path("sample.txt").resolve()
            attachment.write_text("test attachment")
            await call("file_upload", paths=[str(attachment)])
            assert "test attachment" in await call(
                "evaluate", function="() => document.querySelector('input').files[0].text()")
            await call("take_screenshot", filename="test.png", scale="css")
            assert any(p.stat().st_size > 0 for p in Path.cwd().rglob("test.png"))
            Path("browser-ready").touch()
            while not Path("browser-passed").exists():
                await asyncio.sleep(.1)


async def use_time():
    config_path = Path(os.environ["HERMES_HOME"]) / "config.yaml"
    servers = yaml.safe_load(config_path.read_text())["mcp_servers"]
    await use_browser(servers["playwright"])
    server = servers["time"]
    # Feed the actual stdio command a deliberately contaminated per-tool env.
    env = {key: "fixture" for key in keys + ["DEEPSEEK_API_KEY"]}
    params = StdioServerParameters(command=server["command"], args=server["args"], env=env)
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
            assert "Pacific/Auckland" in tools["get_current_time"].input_schema["properties"]["timezone"]["description"]
            result = await session.call_tool("get_current_time", {"timezone": "UTC"})
            assert not result.is_error
            assert json.loads(result.content[0].text)["timezone"] == "UTC"
            result = await session.call_tool("convert_time", {
                "source_timezone": "UTC", "time": "12:00", "target_timezone": "Asia/Taipei",
            })
            assert not result.is_error
            assert json.loads(result.content[0].text)["target"]["datetime"][11:16] == "20:00"
            Path("time-mcp-ready").touch()
            await asyncio.Event().wait()


if gateway:
    asyncio.run(use_time())
else:
    Path("backend-env-ready").touch()
    signal.pause()
