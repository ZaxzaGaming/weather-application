const accountList = document.getElementById("accountList");
const accountStatus = document.getElementById("accountStatus");
const createStatus = document.getElementById("createStatus");
let currentUsername = "";
let layoutState = {layouts: {}, active: "Default", assignments: {}};

async function csrfHeaders() {
    const response = await fetch("/api/auth/me", {cache: "no-store"});
    if (!response.ok) throw new Error("Your session has expired. Sign in again.");
    const session = await response.json();
    return {"Content-Type": "application/json", "X-CSRF-Token": session.csrfToken};
}

function renderAccounts(users) {
    accountList.replaceChildren();
    users.forEach(user => {
        const row = document.createElement("div");
        row.className = "account-row";

        const primary = document.createElement("div");
        primary.className = "account-primary";

        const identity = document.createElement("div");
        identity.className = "account-identity";
        const username = document.createElement("strong");
        username.textContent = user.displayName || user.username;
        identity.appendChild(username);
        const usernameDetail = document.createElement("span");
        usernameDetail.className = "account-username";
        usernameDetail.textContent = user.username;
        identity.appendChild(usernameDetail);
        if (user.authSource === "directory") {
            const source = document.createElement("span");
            source.className = "account-source";
            source.textContent = "Active Directory";
            identity.appendChild(source);
        }

        const role = document.createElement("select");
        role.setAttribute("aria-label", `Role for ${user.username}`);
        for (const [value, label] of [["viewer", "Viewer"], ["admin", "Administrator"]]) {
            const option = document.createElement("option");
            option.value = value;
            option.textContent = label;
            option.selected = user.role === value;
            role.appendChild(option);
        }
        if (user.authSource === "directory") {
            role.disabled = true;
            role.title = "Role is managed by Active Directory groups.";
        }

        const roleField = document.createElement("label");
        roleField.className = "account-field";
        const roleCaption = document.createElement("span");
        roleCaption.textContent = "Role";
        roleField.append(roleCaption, role);

        const actions = document.createElement("div");
        actions.className = "account-actions";
        const enabledLabel = document.createElement("label");
        enabledLabel.className = "account-enabled";
        const enabled = document.createElement("input");
        enabled.type = "checkbox";
        enabled.checked = user.enabled;
        enabled.setAttribute("aria-label", `Enabled ${user.username}`);
        const enabledText = document.createElement("span");
        enabledText.textContent = "Enabled";
        enabledLabel.append(enabled, enabledText);

        const save = document.createElement("button");
        save.type = "button";
        save.className = "account-save";
        save.textContent = "Save changes";

        const resetPassword = document.createElement("input");
        resetPassword.type = "password";
        resetPassword.minLength = 12;
        resetPassword.maxLength = 1024;
        resetPassword.autocomplete = "new-password";
        resetPassword.placeholder = "Leave blank to keep current";
        resetPassword.setAttribute("aria-label", `New password for ${user.username}`);
        if (user.authSource === "directory") {
            resetPassword.hidden = true;
            resetPassword.disabled = true;
        }

        if (user.username === currentUsername) {
            role.disabled = true;
            enabled.disabled = true;
            resetPassword.disabled = true;
            save.disabled = true;
            save.title = "Use another administrator account to change this account.";
        }
        save.addEventListener("click", async () => {
            save.disabled = true;
            WeatherNotification.clear();
            accountStatus.textContent = "Saving account...";
            try {
                const payload = {
                    username: user.username,
                    enabled: enabled.checked
                };
                if (user.authSource !== "directory") payload.role = role.value;
                if (resetPassword.value) payload.password = resetPassword.value;
                const response = await fetch("/api/admin/users", {
                    method: "PUT",
                    headers: await csrfHeaders(),
                    body: JSON.stringify(payload)
                });
                const result = await response.json();
                if (!response.ok) throw new Error(result.error || "Could not update account.");
                resetPassword.value = "";
                WeatherNotification.show(`Updated ${result.user.username}.`, accountStatus);
                await loadAccounts();
            } catch (error) {
                accountStatus.textContent = error.message || "Could not update account.";
            } finally {
                save.disabled = false;
            }
        });

        const layoutLabel = document.createElement("fieldset");
        layoutLabel.className = "account-field account-layout";
        layoutLabel.disabled = user.role === "admin";
        const layoutCaption = document.createElement("legend");
        layoutCaption.textContent = "Dashboard layouts";
        layoutLabel.appendChild(layoutCaption);
        const assignedLayouts = new Set(
            layoutState.assignments[user.username.toLowerCase()] || []
        );
        const layoutCheckboxes = [];
        const saveAssignedLayouts = async () => {
            WeatherNotification.clear();
            accountStatus.textContent = "Saving layouts...";
            try {
                const layouts = layoutCheckboxes
                    .filter(checkbox => checkbox.checked)
                    .map(checkbox => checkbox.value);
                const response = await fetch("/api/dashboard-layout/assignment", {
                    method: "PUT",
                    headers: await csrfHeaders(),
                    body: JSON.stringify({username: user.username, layouts})
                });
                const result = await response.json();
                if (!response.ok) throw new Error(result.error || "Could not save layouts.");
                WeatherNotification.show(layouts.length
                    ? `${user.username} will see: ${layouts.join(", ")}.`
                    : `${user.username} will see the default layout (${layoutState.active}).`, accountStatus);
            } catch (error) {
                accountStatus.textContent = error.message || "Could not save layouts.";
            }
        };
        Object.keys(layoutState.layouts).forEach(name => {
            const label = document.createElement("label");
            const checkbox = document.createElement("input");
            checkbox.type = "checkbox";
            checkbox.value = name;
            checkbox.checked = user.role === "admin" || assignedLayouts.has(name);
            checkbox.setAttribute(
                "aria-label",
                `Show the ${name} layout to ${user.username}`
            );
            checkbox.addEventListener("change", saveAssignedLayouts);
            const caption = name === layoutState.active ? `${name} (default)` : name;
            label.append(checkbox, document.createTextNode(caption));
            layoutLabel.appendChild(label);
            layoutCheckboxes.push(checkbox);
        });
        const layoutHint = document.createElement("span");
        layoutHint.className = "account-layout-hint";
        layoutHint.textContent = user.role === "admin"
            ? "Administrators can access all dashboard layouts."
            : `None ticked: the user sees the default layout (${layoutState.active}). Viewer location access comes from visible widgets in these layouts.`;
        layoutLabel.appendChild(layoutHint);

        const accountSettings = document.createElement("div");
        accountSettings.className = "account-settings";
        if (user.authSource !== "directory") {
            const passwordField = document.createElement("label");
            passwordField.className = "account-field account-password";
            const passwordCaption = document.createElement("span");
            passwordCaption.textContent = "Reset password";
            passwordField.append(passwordCaption, resetPassword);
            accountSettings.appendChild(passwordField);
        }
        accountSettings.appendChild(layoutLabel);

        actions.append(enabledLabel, save);
        primary.append(identity, roleField, actions);
        row.append(primary, accountSettings);
        accountList.appendChild(row);
    });
}

async function loadAccounts() {
    const sessionResponse = await fetch("/api/auth/me", {cache: "no-store"});
    if (!sessionResponse.ok) throw new Error("Your session has expired. Sign in again.");
    currentUsername = (await sessionResponse.json()).username;
    const [usersResponse, layoutResponse] = await Promise.all([
        fetch("/api/admin/users", {cache: "no-store"}),
        fetch("/api/dashboard-layout", {cache: "no-store"})
    ]);
    if (!usersResponse.ok) throw new Error("Could not load user accounts.");
    if (!layoutResponse.ok) throw new Error("Could not load dashboard layouts.");
    const state = await layoutResponse.json();
    layoutState = {
        layouts: state.layouts || {},
        active: state.active || "Default",
        assignments: state.assignments || {}
    };
    const usersPayload = await usersResponse.json();
    renderAccounts(usersPayload.users || []);
}

document.getElementById("createAccountForm").addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    WeatherNotification.clear();
    createStatus.textContent = "Creating account...";
    try {
        const response = await fetch("/api/admin/users", {
            method: "POST",
            headers: await csrfHeaders(),
            body: JSON.stringify({
                username: document.getElementById("newUsername").value,
                password: document.getElementById("newPassword").value,
                role: document.getElementById("newRole").value
            })
        });
        const payload = await response.json();
        if (!response.ok) throw new Error(payload.error || "Could not create account.");
        form.reset();
        WeatherNotification.show(`Created ${payload.user.username}.`, createStatus);
        await loadAccounts();
    } catch (error) {
        createStatus.textContent = error.message || "Could not create account.";
    } finally {
        button.disabled = false;
    }
});

loadAccounts().catch(error => {
    accountStatus.textContent = error.message || "Could not load user accounts.";
});
