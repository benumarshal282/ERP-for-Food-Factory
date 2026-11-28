import os

import psycopg
from psycopg.rows import dict_row

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql:///snacks")


def connect(url=None):
    return psycopg.connect(url or DATABASE_URL, row_factory=dict_row)
