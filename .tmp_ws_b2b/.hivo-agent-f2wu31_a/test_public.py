from sheet import column_at

def test_quoted_column():
    assert column_at('id,"city,state",count', "city,state") == 1
