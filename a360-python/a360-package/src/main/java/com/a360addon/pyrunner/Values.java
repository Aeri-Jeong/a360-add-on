package com.a360addon.pyrunner;

import com.automationanywhere.botcommand.data.Value;
import com.automationanywhere.botcommand.data.impl.BooleanValue;
import com.automationanywhere.botcommand.data.impl.DictionaryValue;
import com.automationanywhere.botcommand.data.impl.ListValue;
import com.automationanywhere.botcommand.data.impl.NumberValue;
import com.automationanywhere.botcommand.data.impl.StringValue;
import com.automationanywhere.core.security.SecureString;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** A360 값 <-> 보통 Java 값(JSON으로 바꾸기 쉬운 형태). */
public final class Values {

    private Values() {}

    /** A360 값을 Map/List/String/Long/Double/Boolean 으로 바꾼다. 사전·목록은 안쪽까지 바꾼다. */
    public static Object toPlain(Value<?> v) {
        if (v == null) return null;
        if (v instanceof DictionaryValue) {
            Map<String, Object> m = new LinkedHashMap<>();
            Map<String, Value> src = ((DictionaryValue) v).get();
            if (src != null) for (Map.Entry<String, Value> e : src.entrySet()) m.put(e.getKey(), toPlain(e.getValue()));
            return m;
        }
        if (v instanceof ListValue) {
            List<Object> l = new ArrayList<>();
            List<Value> src = ((ListValue<?>) v).get();
            if (src != null) for (Value x : src) l.add(toPlain(x));
            return l;
        }
        if (v instanceof NumberValue) {
            Double d = ((NumberValue) v).get();
            if (d == null) return null;
            if (d == Math.rint(d) && !d.isInfinite() && Math.abs(d) < 1e15) return d.longValue();
            return d;
        }
        if (v instanceof BooleanValue) return ((BooleanValue) v).get();
        Object raw = v.get();
        return raw == null ? null : String.valueOf(raw);
    }

    public static Map<String, Object> toPlainMap(Map<String, Value> m) {
        Map<String, Object> out = new LinkedHashMap<>();
        if (m != null) for (Map.Entry<String, Value> e : m.entrySet()) out.put(e.getKey(), toPlain(e.getValue()));
        return out;
    }

    public static DictionaryValue toDictionary(Map<String, String> m) {
        Map<String, Value> out = new LinkedHashMap<>();
        for (Map.Entry<String, String> e : m.entrySet()) out.put(e.getKey(), new StringValue(e.getValue()));
        return new DictionaryValue(out);
    }

    public static String typeName(Value<?> v) {
        if (v == null) return "null";
        if (v instanceof DictionaryValue) return "dictionary";
        if (v instanceof ListValue) return "list";
        if (v instanceof NumberValue) return "number";
        if (v instanceof BooleanValue) return "boolean";
        if (v instanceof StringValue) return "string";
        return v.getClass().getSimpleName();
    }

    public static String reveal(SecureString s) {
        return s == null ? null : s.getInsecureString();
    }

    public static boolean blank(String s) {
        return s == null || s.trim().isEmpty();
    }
}
