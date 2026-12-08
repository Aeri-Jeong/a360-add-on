package com.a360addon.pyrunner;

import com.automationanywhere.botcommand.data.Value;
import com.automationanywhere.botcommand.data.impl.DictionaryValue;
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
import java.util.Map;

import static com.automationanywhere.commandsdk.model.AttributeType.CHECKBOX;
import static com.automationanywhere.commandsdk.model.AttributeType.CREDENTIAL;
import static com.automationanywhere.commandsdk.model.AttributeType.DICTIONARY;
import static com.automationanywhere.commandsdk.model.AttributeType.NUMBER;
import static com.automationanywhere.commandsdk.model.AttributeType.TEXT;
import static com.automationanywhere.commandsdk.model.DataType.STRING;

/** 승인된 Python 과제를 launcher.py로 실행한다 (기본 Python Script 패키지의 Open/Execute/Close 4줄을 대신한다). */
@BotCommand
@CommandPkg(name = "runTask", label = "[[runTask.label]]", node_label = "[[runTask.node_label]]",
        description = "[[runTask.description]]", icon = "pyrunner.svg",
        return_label = "[[runTask.return_label]]", return_type = DataType.DICTIONARY,
        return_sub_type = STRING, return_required = true)
public class RunTask {

    /** launcher가 venv를 만들고 소스를 받는 시간 여유 (과제 제한 시간에 더한다). */
    static final long LAUNCHER_GRACE_SEC = 900;

    @Execute
    public DictionaryValue action(
            @Idx(index = "1", type = TEXT) @Pkg(label = "[[common.python.label]]", description = "[[common.python.description]]",
                    default_value = "python", default_value_type = STRING) @NotEmpty String python,
            @Idx(index = "2", type = TEXT) @Pkg(label = "[[runTask.launcher.label]]", description = "[[runTask.launcher.description]]",
                    default_value = "C:\\a360py\\launcher\\launcher.py", default_value_type = STRING) @NotEmpty String launcher,
            @Idx(index = "3", type = TEXT) @Pkg(label = "[[runTask.repo.label]]", description = "[[runTask.repo.description]]")
            @NotEmpty String repo,
            @Idx(index = "4", type = TEXT) @Pkg(label = "[[runTask.tag.label]]", description = "[[runTask.tag.description]]",
                    default_value = "latest", default_value_type = STRING) @NotEmpty String tag,
            @Idx(index = "5", type = TEXT) @Pkg(label = "[[runTask.entry.label]]",
                    default_value = "main.py", default_value_type = STRING) @NotEmpty String entry,
            @Idx(index = "6", type = DICTIONARY) @Pkg(label = "[[common.inputs.label]]", description = "[[common.inputs.description]]")
            Map<String, Value> inputs,
            @Idx(index = "7", type = TEXT) @Pkg(label = "[[common.system.label]]", description = "[[common.system.description]]")
            String system,
            @Idx(index = "8", type = CREDENTIAL) @Pkg(label = "[[common.user.label]]") SecureString user,
            @Idx(index = "9", type = CREDENTIAL) @Pkg(label = "[[common.password.label]]") SecureString password,
            @Idx(index = "10", type = NUMBER) @Pkg(label = "[[common.timeout.label]]", default_value = "1800",
                    default_value_type = DataType.NUMBER) Double timeoutSec,
            @Idx(index = "11", type = CHECKBOX) @Pkg(label = "[[common.fail.label]]", description = "[[common.fail.description]]",
                    default_value = "true", default_value_type = DataType.BOOLEAN) Boolean failOnError) {
        long timeout = timeoutSec == null || timeoutSec <= 0 ? 1800 : timeoutSec.longValue();
        Map<String, Object> payload = payload(repo, tag, entry, Values.toPlainMap(inputs),
                RunScript.secrets(system, Values.reveal(user), Values.reveal(password)), timeout);
        Map<String, String> res = RunScript.execute(python, Arrays.asList(launcher.trim(), "--stdin"), payload,
                timeout + LAUNCHER_GRACE_SEC);
        return RunScript.finish(res, failOnError == null || failOnError);
    }

    static Map<String, Object> payload(String repo, String tag, String entry, Map<String, Object> inputs,
                                       Map<String, Object> secrets, long timeoutSec) {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("repo", repo.trim());
        p.put("tag", tag.trim());
        p.put("entry", entry.trim());
        p.put("inputs", inputs);
        p.put("secrets", secrets);
        p.put("timeout_sec", timeoutSec);
        return p;
    }
}
