import argparse
from getpass import getpass

from psycopg.errors import UniqueViolation
from pydantic import ValidationError

from .auth import create_account
from .models import Credentials
from .storage import Storage


def main():
    parser = argparse.ArgumentParser(description="Provision a DocuVault administrator")
    parser.add_argument("username")
    args = parser.parse_args()
    try:
        credentials = Credentials(username=args.username, password=getpass("Password: "))
    except ValidationError:
        parser.exit(2, "Use a 3–48 character username and a 12–128 character password.\n")
    storage = Storage()
    try:
        storage.initialize()
        with storage.connect() as db:
            create_account(db, credentials.username, credentials.password, "admin")
    except UniqueViolation:
        parser.exit(1, "Username already registered.\n")
    finally:
        storage.mongo.close()
    print(f"Administrator {credentials.username} created.")


if __name__ == "__main__":
    main()
