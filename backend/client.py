# Module-level docstring explaining that this is a minimal interactive CLI smoke-test client for the local API server.
"""Run against the local server after creating an account in the dashboard."""
# Import `getpass` so the user's password is not echoed to the terminal when entered interactively.
from getpass import getpass

# Import `requests` to perform HTTP health checks, authentication, dashboard fetch, and logout calls.
import requests

# Define the base URL of the locally running backend API server.
URL = "http://127.0.0.1:8000"


# Why we need it: Provides an end-to-end interactive sanity check verifying server health, login, authenticated dashboard retrieval, and clean session logout.
# What it does: Checks `/api/health`, prompts for credentials to log in at `/api/login`, queries `/api/dashboard` with the bearer token, prints call count, and logs out in a `finally` block.
def main():
    # Query the unauthenticated health endpoint with a 10-second timeout to verify the server is reachable.
    response = requests.get(URL + "/api/health", timeout=10)
    # Raise an HTTP error immediately if the health check did not return a 2xx status.
    response.raise_for_status()
    # Display the reported server status from the health JSON payload.
    print("Server", response.json()["status"])

    # Prompt for the account email and strip surrounding whitespace.
    email = input("Email: ").strip()
    # Prompt securely for the account password without terminal echo.
    password = getpass("Password: ")
    # Authenticate against `/api/login` using the entered credentials and a 15-second timeout.
    login = requests.post(URL + "/api/login",
                          json={"email": email, "password": password}, timeout=15)
    # Stop early with a clear message if authentication fails (non-200 response).
    if login.status_code != 200:
        # Print the HTTP status code returned by the login endpoint.
        print("Login failed", login.status_code)
        # Return without attempting authenticated requests.
        return

    # Extract the session bearer token from the successful login response.
    token = login.json()["token"]
    # Build the Authorization header required for authenticated API requests.
    headers = {"Authorization": "Bearer " + token}
    # Ensure `/api/logout` runs even if fetching or parsing `/api/dashboard` fails.
    try:
        # Request the authenticated dashboard summary with a 30-second timeout.
        result = requests.get(URL + "/api/dashboard", headers=headers, timeout=30)
        # Raise an exception if the dashboard request failed.
        result.raise_for_status()
        # Extract the top-level `summary` object from the dashboard payload.
        summary = result.json()["summary"]
        # Print the recorded number of model calls from the user's dashboard summary.
        print("Model calls", summary["calls"])
    # Always revoke the temporary session token on exit.
    finally:
        # Post to `/api/logout` with the bearer token and assert the logout succeeded.
        requests.post(URL + "/api/logout", headers=headers, timeout=10).raise_for_status()


# Run the interactive client workflow only when executed directly as a script.
if __name__ == "__main__":
    # Invoke the main client function.
    main()
