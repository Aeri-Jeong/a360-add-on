package com.a360addon.pyrunner;

import com.automationanywhere.botcommand.data.Value;
import com.automationanywhere.botcommand.data.impl.BooleanValue;
import com.automationanywhere.botcommand.data.impl.DictionaryValue;
import com.automationanywhere.botcommand.data.impl.ListValue;
import com.automationanywhere.botcommand.data.impl.NumberValue;
import com.automationanywhere.botcommand.data.impl.StringValue;
import com.automationanywhere.botcommand.exception.BotCommandException;
import com.automationanywhere.core.security.SecureString;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.LinkedHashMap;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

/** 실제 python 프로세스로 입력/출력 왕복을 확인한다 (테스트 PC에 python3 필요). */
class PyRunnerTest {

    static final String PY = System.getenv().getOrDefault("PYRUNNER_TEST_PYTHON", "python3");

    @TempDir
    Path tmp;

    static String str(Value v) {
        return (String) v.get();
    }

    static Map<String, Value> sampleInputs(String longText) {
        Map<String, Value> in = new LinkedHashMap<>();
        in.put("이름", new StringValue("홍길동"));
        in.put("count", new NumberValue(3));
        in.put("rate", new NumberValue(1.5));
        in.put("flag", new BooleanValue(true));
        in.put("items", new ListValue<>(new StringValue("a"), new StringValue("b")));
        Map<String, Value> nested = new LinkedHashMap<>();
        nested.put("k", new StringValue("v"));
        in.put("nested", new DictionaryValue(nested));
        in.put("long", new StringValue(longText));
        return in;
    }

    Path script(String name, String body) throws Exception {
        Path p = tmp.resolve(name);
        Files.write(p, body.getBytes(StandardCharsets.UTF_8));
        return p;
    }

    static final String ECHO_PY = String.join("\n",
            "import json, os, sys",
            "data = json.load(sys.stdin)",
            "i = data['inputs']",
            "s = data['secrets'].get('ERP', {})",
            "print('로그 한 줄')",
            "out = {'status': 'success', 'result': {",
            "  'greeting': '안녕 ' + i['이름'], 'count_plus': i['count'] + 1, 'rate': i['rate'],",
            "  'flag_type': type(i['flag']).__name__, 'items_len': len(i['items']), 'nested_k': i['nested']['k'],",
            "  'long_len': len(i['long']), 'user': s.get('user'), 'pw_len': len(s.get('password', '')),",
            "  'table': [{'a': 1}, {'a': 2}]}}",
            "json.dump(out, open(os.environ['A360PY_OUT'], 'w', encoding='utf-8'), ensure_ascii=False)",
            "");

    @Test
    void runScriptRoundTripsAllTypesCredentialsAndLongText() throws Exception {
        Path py = script("echo.py", ECHO_PY);
        String longText = "가".repeat(200_000);   // 기본 패키지에서 문제였던 긴 입력
        DictionaryValue out = new RunScript().action(PY, py.toString(), sampleInputs(longText), "ERP",
                new SecureString("user1".toCharArray()), new SecureString("p@ss워드".toCharArray()), 60.0, true);
        Map<String, Value> m = out.get();
        assertEquals("success", str(m.get("status")));
        assertEquals("안녕 홍길동", str(m.get("greeting")));
        assertEquals("4", str(m.get("count_plus")));
        assertEquals("1.5", str(m.get("rate")));
        assertEquals("bool", str(m.get("flag_type")));
        assertEquals("2", str(m.get("items_len")));
        assertEquals("v", str(m.get("nested_k")));
        assertEquals("200000", str(m.get("long_len")));
        assertEquals("user1", str(m.get("user")));
        assertEquals("6", str(m.get("pw_len")));
        assertEquals("[{\"a\":1},{\"a\":2}]", str(m.get("table")));
        assertTrue(str(m.get("stdout_tail")).contains("로그 한 줄"));
        assertEquals("0", str(m.get("exit_code")));
        for (Value v : m.values()) assertTrue(v instanceof StringValue);
    }

    @Test
    void pythonErrorStopsBotOrReturnsStatus() throws Exception {
        Path py = script("boom.py", "import sys\nsys.stdin.read()\nraise ValueError('일부러 실패')\n");
        BotCommandException e = assertThrows(BotCommandException.class, () ->
                new RunScript().action(PY, py.toString(), null, null, null, null, 60.0, true));
        assertTrue(e.getMessage().contains("ValueError"), e.getMessage());

        Map<String, Value> m = new RunScript().action(PY, py.toString(), null, null, null, null, 60.0, false).get();
        assertEquals("error", str(m.get("status")));
        assertEquals("1", str(m.get("exit_code")));
        assertTrue(str(m.get("stderr_tail")).contains("일부러 실패"));
    }

    @Test
    void scriptStatusErrorIsRespected() throws Exception {
        Path py = script("st.py", "import json,os\njson.dump({'status':'error','error':{'type':'X','message':'업무 오류'}},"
                + "open(os.environ['A360PY_OUT'],'w',encoding='utf-8'),ensure_ascii=False)\n");
        Map<String, Value> m = new RunScript().action(PY, py.toString(), null, null, null, null, 60.0, false).get();
        assertEquals("error", str(m.get("status")));
        assertEquals("업무 오류", str(m.get("error_message")));
        assertEquals("X", str(m.get("error_type")));
    }

    @Test
    void timeoutKillsProcess() throws Exception {
        Path py = script("slow.py", "import time\ntime.sleep(60)\n");
        long t0 = System.currentTimeMillis();
        Map<String, Value> m = new RunScript().action(PY, py.toString(), null, null, null, null, 2.0, false).get();
        assertTrue(System.currentTimeMillis() - t0 < 20_000);
        assertEquals("error", str(m.get("status")));
        assertEquals("true", str(m.get("timed_out")));
    }

    @Test
    void missingPythonGivesClearMessage() {
        Map<String, Value> m = new RunScript().action("no-such-python-xyz", "x.py", null, null, null, null, 5.0, false).get();
        assertEquals("error", str(m.get("status")));
        assertTrue(str(m.get("error_message")).contains("Python을 실행하지 못했습니다"));
    }

    @Test
    void echoReturnsInputsWithoutPython() {
        Map<String, Value> m = new EchoTest().action(sampleInputs("abc"), "긴 글", new SecureString("1234".toCharArray())).get();
        assertEquals("홍길동", str(m.get("이름")));
        assertEquals("3", str(m.get("count")));
        assertEquals("[\"a\",\"b\"]", str(m.get("items")));
        assertEquals("{\"k\":\"v\"}", str(m.get("nested")));
        assertEquals("7", str(m.get("_count")));
        assertEquals("4", str(m.get("_secret_length")));
        assertTrue(str(m.get("_types")).contains("count=number"));
    }

    /** 실제 launcher.py를 --stdin으로 부른다. 과제 저장소에 닿을 수 없으므로 launcher가 오류 결과를 돌려줘야 한다. */
    @Test
    void runTaskTalksToRealLauncher() throws Exception {
        Path launcher = Paths.get(System.getProperty("pyrunner.launcher", "../launcher/launcher.py")).toAbsolutePath();
        org.junit.jupiter.api.Assumptions.assumeTrue(Files.isRegularFile(launcher), "launcher.py 없음: " + launcher);
        Path home = tmp.resolve("home");
        Path cfg = tmp.resolve("launcher.py");
        Files.copy(launcher, cfg);
        Files.write(tmp.resolve("launcher.config.json"),
                ("{\"home\": \"" + home.toString().replace("\\", "/") + "\", \"github_api\": \"http://127.0.0.1:9\"}")
                        .getBytes(StandardCharsets.UTF_8));
        Map<String, Value> m = new RunTask().action(PY, cfg.toString(), "org/없는과제", "latest", "main.py",
                sampleInputs("x"), "ERP", new SecureString("u".toCharArray()), new SecureString("p".toCharArray()),
                60.0, false).get();
        assertEquals("error", str(m.get("status")), m.toString());
        assertTrue(str(m.get("summary")).startsWith("error"), m.toString());
        assertFalse(str(m.get("raw_json")).isEmpty());
    }
}
