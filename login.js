const authForm = document.getElementById("authForm");
const authStatus = document.getElementById("authStatus");
const authHeading = document.getElementById("authHeading");
const authInstructions = document.getElementById("authInstructions");
const passwordInput = document.getElementById("password");
const submitButton = document.getElementById("submitButton");
let setupRequired = false;
let setupToken = "";
const authSource = document.getElementById("authSource");
authSource.addEventListener("change", () => {
    const directory = authSource.value === "directory";
    document.getElementById("username").maxLength = directory ? 254 : 32;
    passwordInput.minLength = directory ? 1 : 12;
    authInstructions.textContent = directory
        ? "Use your directory username or user@domain. Access requires an authorized directory group. To change your password, use your organisation's normal Windows or Active Directory password process."
        : "Use your local application account.";
});

if (new URLSearchParams(window.location.search).get("passwordChanged") === "1") {
    authStatus.textContent = "Password changed. Sign in with your new password.";
}

async function initializeLogin() {
    try {
        const response = await fetch("/api/auth/status", {cache: "no-store"});
        if (!response.ok) throw new Error("Authentication service is unavailable.");
        const status = await response.json();
        setupRequired = status.setupRequired;
        setupToken = status.setupToken || "";
        document.getElementById("authSourceRow").hidden = setupRequired || !status.directoryEnabled;
        if (setupRequired) {
            authHeading.textContent = "Create administrator account";
            authInstructions.textContent = "First-time setup is available only on the server computer. Use a password with at least 12 characters.";
            passwordInput.autocomplete = "new-password";
            submitButton.textContent = "Create administrator";
        }
    } catch (error) {
        authStatus.textContent = error.message || "Could not reach the authentication service.";
    }
}

authForm.addEventListener("submit", async event => {
    event.preventDefault();
    submitButton.disabled = true;
    authStatus.textContent = "Working...";
    try {
        const response = await fetch(setupRequired ? "/api/auth/bootstrap" : "/api/auth/login", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                ...(setupRequired ? {"X-Setup-Token": setupToken} : {})
            },
            body: JSON.stringify({
                username: document.getElementById("username").value,
                password: passwordInput.value,
                authSource: setupRequired ? "local" : authSource.value
            })
        });
        const payload = await response.json();
        if (!response.ok) throw new Error(payload.error || "Sign in failed.");
        try {
            localStorage.setItem("weatherCurrentUser", payload.username);
        } catch (storageError) {
            console.warn("Could not scope browser preferences to this user", storageError);
        }
        window.location.replace("/index.html");
    } catch (error) {
        authStatus.textContent = error.message || "Sign in failed.";
    } finally {
        submitButton.disabled = false;
    }
});

initializeLogin();
