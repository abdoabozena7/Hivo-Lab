from columns import parse_header

def column_at(header, column):
    return parse_header(header).index(column)
