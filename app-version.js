fetch("app-version.json", {cache: "no-store"})
    .then(response => {
        if (!response.ok) {
            throw new Error(`Version request failed: ${response.status}`);
        }
        return response.json();
    })
    .then(payload => {
        if (typeof payload.version !== "string" || !payload.version.trim()) {
            return;
        }

        document.querySelectorAll("[data-app-version]").forEach(element => {
            element.textContent = `v${payload.version.trim()}`;
        });
    })
    .catch(error => console.warn("Application version unavailable", error));

const primaryNavigation = document.querySelector(".primary-nav");
if (primaryNavigation) {
    if (!primaryNavigation.id) primaryNavigation.id = "primary-navigation";

    const menuButton = document.createElement("button");
    menuButton.type = "button";
    menuButton.className = "mobile-menu-toggle";
    menuButton.setAttribute("aria-controls", primaryNavigation.id);
    menuButton.setAttribute("aria-expanded", "false");
    menuButton.setAttribute("aria-label", "Open navigation menu");
    menuButton.innerHTML = `
        <span class="mobile-menu-icon" aria-hidden="true">
            <span></span><span></span><span></span>
        </span>
        <span class="mobile-menu-label">Menu</span>
    `;
    primaryNavigation.before(menuButton);

    const closeMenu = () => {
        primaryNavigation.classList.remove("is-open");
        menuButton.setAttribute("aria-expanded", "false");
        menuButton.setAttribute("aria-label", "Open navigation menu");
    };

    menuButton.addEventListener("click", () => {
        const isOpen = menuButton.getAttribute("aria-expanded") !== "true";
        menuButton.setAttribute("aria-expanded", String(isOpen));
        menuButton.setAttribute(
            "aria-label",
            isOpen ? "Close navigation menu" : "Open navigation menu"
        );
        primaryNavigation.classList.toggle("is-open", isOpen);
    });

    primaryNavigation.addEventListener("click", event => {
        if (event.target.closest("a")) closeMenu();
    });

    document.addEventListener("keydown", event => {
        if (event.key === "Escape" && menuButton.getAttribute("aria-expanded") === "true") {
            closeMenu();
            menuButton.focus();
        }
    });

    document.addEventListener("click", event => {
        if (
            menuButton.getAttribute("aria-expanded") === "true" &&
            !primaryNavigation.contains(event.target) &&
            !menuButton.contains(event.target)
        ) {
            closeMenu();
        }
    });
}

fetch("/api/auth/me", {cache: "no-store"})
    .then(response => {
        if (response.status === 401) {
            window.location.replace("/login.html");
            return null;
        }
        if (!response.ok) {
            throw new Error(`Authentication request failed: ${response.status}`);
        }
        return response.json();
    })
    .then(user => {
        if (!user) return;
        if (user.authSource === "directory") {
            const passwordForm = document.getElementById("change-password-form");
            if (passwordForm) {
                passwordForm.hidden = true;
                const note = document.createElement("p");
                note.textContent = "Change your Active Directory password through your organization's account tools.";
                passwordForm.before(note);
            }
        }

        try {
            localStorage.setItem("weatherCurrentUser", user.username);
        } catch (error) {
            console.warn("Could not scope browser preferences to this user", error);
        }

        const navigation = document.querySelector(".primary-nav");
        if (!navigation) return;

        if (user.role === "admin") {
            if (!navigation.querySelector('a[href="users.html"]')) {
                const usersLink = document.createElement("a");
                usersLink.href = "users.html";
                usersLink.textContent = "Users";
                navigation.appendChild(usersLink);
            }
            if (!navigation.querySelector('a[href="health.html"]')) {
                const healthLink = document.createElement("a");
                healthLink.href = "health.html";
                healthLink.textContent = "Health";
                if (location.pathname.endsWith("/health.html")) {
                    healthLink.className = "nav-current";
                    healthLink.setAttribute("aria-current", "page");
                }
                navigation.appendChild(healthLink);
            }
        } else {
            document.querySelectorAll('a[href="settings.html"], a[href="users.html"], a[href="health.html"]').forEach(link => link.remove());
        }

        if (!navigation.querySelector('a[href="preferences.html"]')) {
            const preferencesLink = document.createElement("a");
            preferencesLink.href = "preferences.html";
            preferencesLink.textContent = "Preferences";
            navigation.appendChild(preferencesLink);
        }

        [
            "index.html",
            "history.html",
            "reports.html",
            "settings.html",
            "preferences.html",
            "users.html",
            "health.html"
        ].forEach(href => {
            const link = navigation.querySelector(`a[href="${href}"]`);
            if (link) navigation.appendChild(link);
        });

        const identity = document.createElement("span");
        identity.className = "session-identity";
        identity.textContent = `${user.displayName || user.username} · ${user.role}`;
        navigation.appendChild(identity);

        const logoutButton = document.createElement("button");
        logoutButton.type = "button";
        logoutButton.className = "session-logout";
        logoutButton.textContent = "Sign out";
        logoutButton.addEventListener("click", async () => {
            const response = await fetch("/api/auth/logout", {
                method: "POST",
                headers: {"X-CSRF-Token": user.csrfToken}
            });
            if (response.ok) window.location.replace("/login.html");
        });
        navigation.appendChild(logoutButton);
    })
    .catch(error => console.warn("Application access mode unavailable", error));