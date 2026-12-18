"""Run against the local server after creating an account in the dashboard."""
from getpass import getpass

import requests

URL = "http://127.0.0.1:8000"


def main():
    response = requests.get(URL + "/api/health", timeout=10)
    response.raise_for_status()
    print("Server", response.json()["status"])

    email = input("Email: ").strip()
    password = getpass("Password: ")
    login = requests.post(URL + "/api/login",
                          json={"email": email, "password": password}, timeout=15)
    if login.status_code != 200:
        print("Login failed", login.status_code)
        return

    token = login.json()["token"]
    headers = {"Authorization": "Bearer " + token}
    try:
        result = requests.get(URL + "/api/dashboard", headers=headers, timeout=30)
        result.raise_for_status()
        summary = result.json()["summary"]
        print("Model calls", summary["calls"])
    finally:
        requests.post(URL + "/api/logout", headers=headers, timeout=10).raise_for_status()


if __name__ == "__main__":
    main()
