import sys

if sys.version_info < (3, 11):
    sys.exit("lattiq needs Python 3.11 or newer (try: python3.13 -m lattiq.cli ...)")
