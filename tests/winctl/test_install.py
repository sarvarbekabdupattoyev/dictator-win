import json

from dictator.contracts import ConfirmResult, ToolContext
from dictator.core.harness import Harness
from dictator.core.paths import Paths
from dictator.winctl import WinCtl, install


class Desk:
    name = "ui"

    def __init__(self, answer="approved"):
        self.answer = answer
        self.asked = []

    async def ask(self, request):
        self.asked.append(request)
        return ConfirmResult(answer=self.answer, answered_by="ui")

    async def resolved(self, request, result):
        pass


def make(tmp_path):
    harness = Harness(Paths(tmp_path / "home"))
    winctl = install(harness)
    return harness, winctl


def test_install_registers_guest_compatible_services(tmp_path):
    harness, winctl = make(tmp_path)
    assert isinstance(winctl, WinCtl) and harness.components["winctl"] is winctl
    mac, macmcp = harness.tool_services["mac"], harness.tool_services["macmcp"]
    names = [t["name"] for t in mac.tools()]
    assert names == ["show_notification", "set_volume", "add_reminder", "create_note", "today_events", "open_link",
                     "run_powershell", "get_windows_guide", "inspect_windows_apps", "operate_windows_apps",
                     "get_windows_file"]
    assert len(set(names)) == len(names)
    assert [t["name"] for t in macmcp.tools()] == ["list_mac_tools", "call_mac_tool", "get_mac_file"]
    for service in (mac, macmcp):
        assert service.timeout > 0 and "Windows" in service.instructions
        for tool in service.tools():
            assert tool["inputSchema"]["type"] == "object" and tool["description"]
            json.dumps(tool)
    assert winctl.files.dictator_home == str(harness.paths.home)


async def test_calls_go_through_the_harness_approvals(tmp_path):
    harness, _winctl = make(tmp_path)
    desk = Desk("declined")
    harness.approvals.add_desk(desk)
    mac = harness.tool_services["mac"]
    result = await mac.call("open_link", {"url": "https://example.com"}, ToolContext(chat="local-1"))
    assert not result.ok and result.error == "The user declined this request."
    assert desk.asked[0].kind == "script" and "https://example.com" in desk.asked[0].text
    result = await mac.call("open_link", {"url": "ftp://x"}, ToolContext())
    assert not result.ok and "https" in result.error
    result = await mac.call("nope", {}, ToolContext())
    assert not result.ok and "unknown" in result.error
    guide = await mac.call("get_windows_guide", {}, ToolContext())
    assert guide.ok and "Fast path" in guide.result and guide.fence is None


async def test_macmcp_empty_catalog_and_file_errors(tmp_path):
    harness, _winctl = make(tmp_path)
    macmcp = harness.tool_services["macmcp"]
    listed = await macmcp.call("list_mac_tools", {}, ToolContext())
    assert listed.ok and listed.result["servers"] == [] and "Windows servers" in listed.result["note"]
    bad = await macmcp.call("call_mac_tool", {"server": "x"}, ToolContext())
    assert not bad.ok and "expected" in bad.error
    blocked = await macmcp.call("get_mac_file", {"path": str(harness.paths.config)}, ToolContext())
    assert not blocked.ok and ("Dictator's own data" in blocked.error or "AppData" in blocked.error)
    to_json = blocked.to_json()
    assert to_json == {"ok": False, "error": blocked.error}


async def test_permissions_file_controls_the_services(tmp_path):
    harness, winctl = make(tmp_path)
    winctl.permissions.change(lambda p: p.apply(["disable"]))
    result = await harness.tool_services["mac"].call("set_volume", {"level": 5}, ToolContext())
    assert not result.ok and result.error == "Windows scripts are turned off in Dictator"
    result = await harness.tool_services["mac"].call("run_powershell", {"script": "Get-Date"}, ToolContext())
    assert not result.ok and "turned off" in result.error
    result = await harness.tool_services["mac"].call("inspect_windows_apps", {"command": "list-apps"}, ToolContext())
    assert not result.ok and "turned off" in result.error
    assert (tmp_path / "home" / "state" / "windows-permissions.json").exists()
