package com.a360addon.pyrunner;

import com.automationanywhere.botcommand.data.Value;
import com.automationanywhere.botcommand.data.impl.DictionaryValue;
import com.automationanywhere.botcommand.exception.BotCommandException;
import com.automationanywhere.commandsdk.annotations.BotCommand;
import com.automationanywhere.commandsdk.annotations.CommandPkg;
import com.automationanywhere.commandsdk.annotations.Execute;
import com.automationanywhere.commandsdk.annotations.Idx;
import com.automationanywhere.commandsdk.annotations.Pkg;
import com.automationanywhere.commandsdk.annotations.rules.NotEmpty;
import com.automationanywhere.commandsdk.model.DataType;
import com.automationanywhere.core.security.SecureString;

import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static com.automationanywhere.commandsdk.model.AttributeType.CHECKBOX;
import static com.automationanywhere.commandsdk.model.AttributeType.CREDENTIAL;
import static com.automationanywhere.commandsdk.model.AttributeType.DICTIONARY;
import static com.automationanywhere.commandsdk.model.AttributeType.NUMBER;
import static com.automationanywhere.commandsdk.model.AttributeType.TEXT;
import static com.automationanywhere.commandsdk.model.DataType.STRING;

/**
 * 아무 .py 파일이나 실행한다. 입력은 stdin JSON {"inputs": {...}, "secrets": {"이름": {"user","password"}}},
 * 결과는 Python이 환경 변수 A360PY_OUT 파일에 JSON 객체로 쓴다.
 */
@BotCommand
@CommandPkg(name = "runScript", label = "[[runScript.label]]", node_label = "[[runScript.node_label]]",
        description = "[[runScript.description]]", icon = "pyrunner.svg",
        return_label = "[[runScript.return_label]]", return_type = DataType.DICTIONARY,
        return_sub_type = STRING, return_required = true)
public class RunScript {

    @Execute
    public DictionaryValue action(
            @Idx(index = "1", type = TEXT) @Pkg(label = "[[common.python.label]]", description = "[[common.python.description]]",
                    default_value = "python", default_value_type = STRING) @NotEmpty String python,
            @Idx(index = "2", type = TEXT) @Pkg(label = "[[runScript.script.label]]", description = "[[runScript.script.description]]")
            @NotEmpty String script,
            @Idx(index = "3", type = DICTIONARY) @Pkg(label = "[[common.inputs.label]]", description = "[[common.inputs.description]]")
            Map<String, Value> inputs,
            @Idx(index = "4", type = TEXT) @Pkg(label = "[[common.system.label]]", description = "[[common.system.description]]")
            String system,
            @Idx(index = "5", type = CREDENTIAL) @Pkg(label = "[[common.user.label]]") SecureString user,
            @Idx(index = "6", type = CREDENTIAL) @Pkg(label = "[[common.password.label]]") SecureString password,
            @Idx(index = "7", type = NUMBER) @Pkg(label = "[[common.timeout.label]]", default_value = "600",
                    default_value_type = DataType.NUMBER) Double timeoutSec,
            @Idx(index = "8", type = CHECKBOX) @Pkg(label = "[[common.fail.label]]", description = "[[common.fail.description]]",
                    default_value = "true", default_value_type = DataType.BOOLEAN) Boolean failOnError) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("inputs", Values.toPlainMap(inputs));
        payload.put("secrets", secrets(system, Values.reveal(user), Values.reveal(password)));
        long timeout = timeoutSec == null || timeoutSec <= 0 ? 600 : timeoutSec.longValue();
        Map<String, String> res = execute(python, Arrays.asList(script), payload, timeout);
        return finish(res, failOnError == null || failOnError);
    }

    static Map<String, Object> secrets(String system, String user, String password) {
        Map<String, Object> s = new LinkedHashMap<>();
        if (!Values.blank(system)) {
            Map<String, String> c = new LinkedHashMap<>();
            c.put("user", user == null ? "" : user);
            c.put("password", password == null ? "" : password);
            s.put(system.trim(), c);
        }
        return s;
    }

    static Map<String, String> execute(String python, List<String> args, Map<String, Object> payload, long timeoutSec) {
        String json = ResultMap.GSON.toJson(payload);
        return ResultMap.build(PyCall.run(python.trim(), args, json, timeoutSec, null));
    }

    static DictionaryValue finish(Map<String, String> res, boolean failOnError) {
        if (failOnError && !"success".equals(res.get("status"))) {
            throw new BotCommandException("Python 실행 실패: " + res.getOrDefault("summary", res.get("error_message")));
        }
        return Values.toDictionary(res);
    }
}
