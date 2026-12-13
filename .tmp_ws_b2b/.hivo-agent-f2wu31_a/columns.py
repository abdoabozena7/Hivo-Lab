import csv
from io import StringIO

def parse_header(header):
    return [name.strip() for name in header.split(",")]
