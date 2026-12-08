package com.a360addon.pyrunner;

import com.automationanywhere.botcommand.data.Value;
import com.automationanywhere.botcommand.data.impl.DictionaryValue;
import com.automationanywhere.commandsdk.annotations.BotCommand;
import com.automationanywhere.commandsdk.annotations.CommandPkg;
import com.automationanywhere.commandsdk.annotations.Execute;
import com.automationanywhere.commandsdk.annotations.Idx;
import com.automationanywhere.commandsdk.annotations.Pkg;
import com.automationanywhere.core.security.SecureString;

import java.util.LinkedHashMap;
import java.util.Map;

import static com.automationanywhere.commandsdk.model.AttributeType.CREDENTIAL;
import static com.automationanywhere.commandsdk.model.AttributeType.DICTIONARY;
import static com.automationanywhere.commandsdk.model.AttributeType.TEXTAREA;
import static com.automationanywhere.commandsdk.model.DataType.STRING;

/** 테스트 1용: Python 없이 입력을 그대로 돌려준다. 패키지 설치와 입력/출력 왕복만 확인한다. */
@BotCommand
@CommandPkg(name = "echoTest", label = "[[echoTest.label]]", node_label = "[[echoTest.node_label]]",
        description = "[[echoTest.description]]", icon = "pyrunner.svg",
        return_label = "[[echoTest.return_label]]", return_type = com.automationanywhere.commandsdk.model.DataType.DICTIONARY,
        return_sub_type = STRING, return_required = true)
public class EchoTest {

    @Execute
    public DictionaryValue action(
            @Idx(index = "1", type = DICTIONARY) @Pkg(label = "[[echoTest.inputs.label]]") Map<String, Value> inputs,
            @Idx(index = "2", type = TEXTAREA) @Pkg(label = "[[echoTest.text.label]]") String text,
            @Idx(index = "3", type = CREDENTIAL) @Pkg(label = "[[echoTest.secret.label]]") SecureString secret) {
        return Values.toDictionary(echo(inputs, text, Values.reveal(secret)));
    }

    static Map<String, String> echo(Map<String, Value> inputs, String text, String secret) {
        Map<String, String> m = new LinkedHashMap<>();
        StringBuilder types = new StringBuilder();
        int n = 0;
        if (inputs != null) {
            for (Map.Entry<String, Value> e : inputs.entrySet()) {
                Object plain = Values.toPlain(e.getValue());
                m.put(e.getKey(), plain instanceof String ? (String) plain : ResultMap.GSON.toJson(plain));
                if (types.length() > 0) types.append(", ");
                types.append(e.getKey()).append('=').append(Values.typeName(e.getValue()));
                n++;
            }
        }
        m.put("_count", String.valueOf(n));
        m.put("_types", types.toString());
        m.put("_text", text == null ? "" : text);
        m.put("_text_length", String.valueOf(text == null ? 0 : text.length()));
        // 비밀값은 내용 대신 글자 수만 돌려준다 (전달됐는지 확인용)
        m.put("_secret_length", String.valueOf(secret == null ? 0 : secret.length()));
        m.put("status", "success");
        return m;
    }
}
