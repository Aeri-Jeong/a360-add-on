import json
import zipfile

from a360convert.packages import build_catalog, compare, converter_rules, main, read_list


def _jar(path, desc, name="package.json"):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(name, json.dumps(desc))
        z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")


def _cmd(name, *attrs, agent="20.11"):
    return {"name": name, "label": name, "minimumBotAgentVersion": agent,
            "attributes": [{"name": a, "type": "TEXT"} for a in attrs]}


def _jars(tmp_path):
    d = tmp_path / "jars"
    d.mkdir()
    _jar(d / "string.jar", {"name": "String", "packageVersion": "3.5.0-20240101",
                            "commands": [_cmd("assign", "sourceString"), _cmd("split", "source", "delimiter"),
                                         _cmd("reverse", "sourceString", agent="22.100")],
                            "conditionals": [_cmd("stringVariable", "variable", "value", "operator", "matchCase")]})
    _jar(d / "python.jar", {"name": "Python Script", "packageVersion": "2.18.0-20250101",
                            "commands": [_cmd("open", "file"), _cmd("executeFunction", "functionName", "args")]})
    _jar(d / "excel.jar", {"name": "Excel_MS", "packageVersion": "6.1.0",
                           "commands": [_cmd("OpenSpreadsheet", "path")]})
    (d / "broken.jar").write_bytes(b"not a zip")
    with zipfile.ZipFile(d / "nojson.jar", "w") as z:
        z.writestr("a/B.class", "x")
    return d


def test_catalog_reads_package_json_and_reports_failures(tmp_path):
    cat = build_catalog(_jars(tmp_path))
    ok = {p["name"]: p for p in cat["packages"] if "error" not in p}
    assert set(ok) == {"String", "Python Script", "Excel_MS"}
    assert ok["String"]["version"] == "3.5.0-20240101"
    assert ok["String"]["commands"][1]["attributes"] == {"delimiter": "TEXT", "source": "TEXT"}
    errs = {p["jar"]: p["error"] for p in cat["packages"] if "error" in p}
    assert set(errs) == {"broken.jar", "nojson.jar"}


def test_compare_finds_unsupported_and_attribute_drift(tmp_path):
    res = compare(build_catalog(_jars(tmp_path)), converter_rules(), None)
    s = next(p for p in res["packages"] if p["name"] == "String")
    assert s["commands_supported"] == ["assign", "split"]
    assert s["commands_unsupported"] == ["reverse"]
    assert "trim" in s["commands_rule_not_in_catalog"]
    drift = [(x["name"], x["missing"]) for x in s["attribute_drift"]]
    assert ("split", "sourceString") in drift  # 사내 버전은 source로 이름이 바뀐 경우
    assert ("assign", "sourceString") not in drift
    assert res["packages"][0]["name"] == "Excel_MS" and res["packages"][0]["commands_unsupported"] == ["OpenSpreadsheet"]
    assert res["python_script"]["meets_min"] is True
    assert s["needs_newer_bot_agent"] == ["reverse(22.100)"]
    assert "Universal Web Automation" in res["converter_packages_missing_in_catalog"]


def test_list_cross_check_and_cli(tmp_path, capsys):
    jars = _jars(tmp_path)
    lst = tmp_path / "packages.csv"
    lst.write_text("name,version,in_use\nString,3.4.0,Y\nExcel_MS,6.1.0,Y\nEmail,3.0.0,N\n", encoding="utf-8-sig")
    assert read_list(lst)[0] == {"name": "String", "version": "3.4.0", "in_use": "Y"}
    cat = tmp_path / "out" / "catalog.json"
    assert main(["catalog", str(jars), "-o", str(cat)]) == 1  # 깨진 jar가 있으면 1
    assert main(["check", "--catalog", str(cat), "--list", str(lst), "-o", str(tmp_path / "chk")]) == 0
    res = json.loads((tmp_path / "chk" / "coverage.json").read_text(encoding="utf-8"))
    assert res["listed_without_jar"] == ["Email"]
    assert res["jar_not_in_list"] == ["Python Script"]
    assert res["version_mismatch"] == [{"name": "String", "list_version": "3.4.0", "jar_version": "3.5.0-20240101"}]
    summary = (tmp_path / "chk" / "summary.md").read_text(encoding="utf-8")
    assert "| String * | 3.5.0-20240101 | 2/3 | 1/1 | 1 |" in summary
    assert "Python Script: 2.18.0-20250101 (기준 2.17.1 이상: 예)" in summary
    assert "Bot Agent 21.250보다 높은 버전이 필요한 명령: 1개" in summary
