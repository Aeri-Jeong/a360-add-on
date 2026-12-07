from a360convert.expr import Expr, pyname


def X(**types):
    return Expr(types)


def test_pyname():
    assert pyname("sUser") == "sUser"
    assert pyname("my var-1") == "my_var_1"
    assert pyname("1abc") == "v_1abc"
    assert pyname("class") == "class_"


def test_string_template():
    x = X(sA="STRING", nB="NUMBER")
    assert x.value({"type": "STRING", "string": "hi"}) == "'hi'"
    assert x.value({"type": "STRING", "expression": "$sA$"}) == "sA"
    assert x.value({"type": "STRING", "expression": "$nB$"}) == "compat.to_str(nB)"
    assert x.value({"type": "STRING", "expression": "a $sA$ {b} \\ $nB$"}) == 'f"a {sA} {{b}} \\\\ {compat.to_str(nB)}"'


def test_dictionary_list_system_tokens():
    x = X(dR="DICTIONARY")
    assert x.value({"type": "STRING", "expression": "$dR{result}$"}) == "compat.to_str(dR['result'])"
    assert x.token("lItems[0]") == "lItems[0]"
    assert x.token("System:Date") == "compat.sysvar('Date')"
    assert x.token("sN.String:toNumber") == "compat.to_number(sN)"


def test_number_expression():
    x = X(nA="NUMBER", sB="STRING")
    assert x.value({"type": "NUMBER", "number": "2"}) == "2"
    assert x.value({"type": "NUMBER", "expression": "$nA$-1"}) == "nA-1"
    assert x.value({"type": "NUMBER", "expression": "$sB.String:toNumber$ + $nA$"}) == "compat.to_number(sB) + nA"


def test_other_types():
    x = X()
    assert x.value({"type": "BOOLEAN", "boolean": True}) == "True"
    assert x.value({"type": "VARIABLE", "variableName": "lTask Path"}) == "lTask_Path"
    assert x.value({"type": "FILE", "expression": "file://$sDir$/a.csv"}).startswith("compat.file_path(f\"file://{")
    cred = {"type": "CREDENTIAL", "credential": {"name": "ERP", "lockerName": "L", "attributeName": "password"}}
    assert x.value(cred) == "ctx.secret('ERP')['password']"
