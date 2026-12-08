package com.a360addon.pyrunner;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Python 결과를 A360 사전(키 -> 문자열)으로 펼친다. 모든 값은 문자열이라 "String 사전" 변수에 바로 담긴다.
 *  - 결과 JSON 맨 위의 값은 그대로 (숫자·참거짓은 글자로, 묶음은 JSON 글자로)
 *  - "result"가 객체면 그 안의 키도 맨 위로 꺼낸다 (이미 있는 이름이면 "result.키")
 *  - "error"가 객체면 error_type, error_message 처럼 꺼낸다
 *  - 항상 status, exit_code, stdout_tail, stderr_tail, raw_json 을 넣는다
 */
public final class ResultMap {

    static final Gson GSON = new GsonBuilder().disableHtmlEscaping().serializeNulls().create();

    private ResultMap() {}

    public static Map<String, String> build(PyCall.Result r) {
        Map<String, String> m = new LinkedHashMap<>();
        JsonObject obj = null;
        String parseError = null;
        if (r.outJson != null && !r.outJson.isBlank()) {
            try {
                JsonElement e = JsonParser.parseString(r.outJson);
                if (e.isJsonObject()) obj = e.getAsJsonObject();
                else parseError = "결과 파일이 JSON 객체가 아닙니다";
            } catch (RuntimeException e) {
                parseError = "결과 파일 JSON 오류: " + e.getMessage();
            }
        }
        if (obj != null) {
            for (Map.Entry<String, JsonElement> e : obj.entrySet()) m.put(e.getKey(), str(e.getValue()));
            JsonElement res = obj.get("result");
            if (res != null && res.isJsonObject()) {
                for (Map.Entry<String, JsonElement> e : res.getAsJsonObject().entrySet()) {
                    String k = m.containsKey(e.getKey()) ? "result." + e.getKey() : e.getKey();
                    m.put(k, str(e.getValue()));
                }
            }
            JsonElement err = obj.get("error");
            if (err != null && err.isJsonObject()) {
                for (Map.Entry<String, JsonElement> e : err.getAsJsonObject().entrySet()) {
                    m.putIfAbsent("error_" + e.getKey(), str(e.getValue()));
                }
            }
        }
        String status = m.get("status");
        if (status == null || status.isEmpty()) {
            if (r.startError != null || r.timedOut || parseError != null) status = "error";
            else status = r.exitCode == 0 ? "success" : "error";
        }
        if (r.timedOut) {
            status = "error";
            m.putIfAbsent("error_message", "시간 초과로 Python을 강제 종료했습니다");
        }
        if (r.startError != null) m.putIfAbsent("error_message", r.startError);
        if (parseError != null) m.putIfAbsent("error_message", parseError);
        if (!"success".equals(status) && !m.containsKey("error_message") && obj == null) {
            m.put("error_message", "Python 종료 코드 " + r.exitCode + (r.stderrTail.isBlank() ? "" : ": " + lastLine(r.stderrTail)));
        }
        m.put("status", status);
        m.putIfAbsent("summary", "success".equals(status) ? "success" : "error | " + m.getOrDefault("error_message", ""));
        m.put("exit_code", String.valueOf(r.exitCode));
        m.put("timed_out", String.valueOf(r.timedOut));
        m.put("stdout_tail", r.stdoutTail);
        m.put("stderr_tail", r.stderrTail);
        m.put("raw_json", r.outJson == null ? "" : r.outJson);
        return m;
    }

    static String str(JsonElement v) {
        if (v == null || v.isJsonNull()) return "";
        if (v.isJsonPrimitive()) {
            if (v.getAsJsonPrimitive().isNumber()) {
                double d = v.getAsDouble();
                if (d == Math.rint(d) && !Double.isInfinite(d) && Math.abs(d) < 1e15) return String.valueOf((long) d);
            }
            return v.getAsString();
        }
        return GSON.toJson(v);
    }

    static String lastLine(String s) {
        String t = s.strip();
        int i = t.lastIndexOf('\n');
        return i >= 0 ? t.substring(i + 1) : t;
    }
}
