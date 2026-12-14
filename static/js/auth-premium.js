"use strict";

const toast = document.getElementById("authToast");

function showToast(message) {
    if (!toast) {
        window.alert(message);
        return;
    }

    toast.textContent = message;
    toast.classList.add("show");

    window.clearTimeout(showToast.timer);

    showToast.timer = window.setTimeout(() => {
        toast.classList.remove("show");
    }, 2600);
}

document.querySelectorAll("[data-message]").forEach(button => {
    button.addEventListener("click", () => {
        showToast(button.dataset.message);
    });
});

document.querySelectorAll("[data-password-toggle]").forEach(button => {
    button.addEventListener("click", () => {
        const input = document.getElementById(
            button.dataset.passwordToggle
        );

        if (!input) {
            return;
        }

        const isVisible = input.type === "text";

        input.type = isVisible
            ? "password"
            : "text";

        button.textContent = isVisible
            ? "Show"
            : "Hide";
    });
});

const registrationForm =
    document.getElementById("registrationForm");

if (registrationForm) {
    const steps = [
        ...registrationForm.querySelectorAll(".form-step")
    ];

    const progressButtons = [
        ...document.querySelectorAll(".progress-step")
    ];

    const progressFill =
        document.getElementById("progressFill");

    const previousButton =
        document.getElementById("previousStep");

    const nextButton =
        document.getElementById("nextStep");

    const createAccountButton =
        document.getElementById("createAccountButton");

    const usernameInput =
        document.getElementById("username");

    const usernameStatus =
        document.getElementById("usernameStatus");

    const usernamePreview =
        document.getElementById("usernamePreview");

    const previewInitial =
        document.getElementById("previewInitial");

    const generateUsernameButton =
        document.getElementById("generateUsername");

    const firstNameInput =
        document.getElementById("firstName");

    const surnameInput =
        document.getElementById("surname");

    const dateOfBirthInput =
        document.getElementById("dateOfBirth");

    const ageValidation =
        document.getElementById("ageValidation");

    const passwordInput =
        document.getElementById("password");

    const confirmPasswordInput =
        document.getElementById("confirmPassword");

    const passwordStrengthFill =
        document.getElementById("passwordStrengthFill");

    const passwordStrengthLabel =
        document.getElementById("passwordStrengthLabel");

    let currentStep = 0;
    let usernameCheckTimer = null;
    let usernameIsAvailable = false;

    function showStep(stepIndex) {
        currentStep = Math.max(
            0,
            Math.min(stepIndex, steps.length - 1)
        );

        steps.forEach((step, index) => {
            step.classList.toggle(
                "active",
                index === currentStep
            );
        });

        progressButtons.forEach((button, index) => {
            button.classList.toggle(
                "active",
                index <= currentStep
            );
        });

        if (progressFill) {
            progressFill.style.width =
                `${((currentStep + 1) / steps.length) * 100}%`;
        }

        previousButton.hidden =
            currentStep === 0;

        nextButton.hidden =
            currentStep === steps.length - 1;

        createAccountButton.hidden =
            currentStep !== steps.length - 1;

        window.scrollTo({
            top: 0,
            behavior: "smooth"
        });
    }

    function validateCurrentStep() {
        const controls = [
            ...steps[currentStep].querySelectorAll(
                "input, select"
            )
        ];

        for (const control of controls) {
            if (!control.checkValidity()) {
                control.reportValidity();
                return false;
            }
        }

        if (
            currentStep === 1 &&
            !validateAge()
        ) {
            return false;
        }

        if (
            currentStep === 2 &&
            !usernameIsAvailable
        ) {
            usernameInput.setCustomValidity(
                "Choose an available username."
            );

            usernameInput.reportValidity();

            return false;
        }

        return true;
    }

    nextButton.addEventListener("click", () => {
        if (validateCurrentStep()) {
            showStep(currentStep + 1);
        }
    });

    previousButton.addEventListener("click", () => {
        showStep(currentStep - 1);
    });

    progressButtons.forEach((button, index) => {
        button.addEventListener("click", () => {
            if (index < currentStep) {
                showStep(index);
            }
        });
    });

    function calculateAge(dateValue) {
        const birthDate = new Date(
            `${dateValue}T00:00:00`
        );

        if (Number.isNaN(birthDate.getTime())) {
            return null;
        }

        const today = new Date();

        let age =
            today.getFullYear() -
            birthDate.getFullYear();

        const monthDifference =
            today.getMonth() -
            birthDate.getMonth();

        if (
            monthDifference < 0 ||
            (
                monthDifference === 0 &&
                today.getDate() < birthDate.getDate()
            )
        ) {
            age -= 1;
        }

        return age;
    }

    function validateAge() {
        const age = calculateAge(
            dateOfBirthInput.value
        );

        if (age === null) {
            ageValidation.textContent =
                "Enter your date of birth.";

            dateOfBirthInput.setCustomValidity(
                "Enter your date of birth."
            );

            return false;
        }

        if (age < 18) {
            ageValidation.textContent =
                "You must be at least 18 years old.";

            dateOfBirthInput.setCustomValidity(
                "You must be at least 18 years old."
            );

            return false;
        }

        dateOfBirthInput.setCustomValidity("");

        ageValidation.textContent =
            `Age verified: ${age} years old.`;

        ageValidation.style.color =
            "var(--success)";

        return true;
    }

    dateOfBirthInput.addEventListener(
        "change",
        validateAge
    );

    function normalizeUsername(value) {
        let normalized = value
            .normalize("NFKD")
            .replace(/[^\x00-\x7F]/g, "")
            .toLowerCase()
            .replace(/[^a-z0-9_]+/g, "_")
            .replace(/_+/g, "_")
            .replace(/^_+|_+$/g, "")
            .slice(0, 30);

        if (
            normalized &&
            !/^[a-z]/.test(normalized)
        ) {
            normalized =
                `u_${normalized}`.slice(0, 30);
        }

        return normalized;
    }

    function updateUsernamePreview() {
        const username =
            usernameInput.value.trim();

        usernamePreview.textContent =
            username
                ? `@${username}`
                : "@your_username";

        const sourceName =
            firstNameInput.value.trim() ||
            username ||
            "U";

        previewInitial.textContent =
            sourceName.charAt(0).toUpperCase();
    }

    async function checkUsernameAvailability() {
        const username =
            normalizeUsername(usernameInput.value);

        usernameInput.value = username;

        updateUsernamePreview();

        usernameIsAvailable = false;

        usernameInput.setCustomValidity("");

        if (
            !/^[a-z][a-z0-9_]{2,29}$/.test(username)
        ) {
            usernameStatus.textContent =
                "Use 3–30 lowercase letters, numbers or underscores.";

            usernameStatus.className =
                "field-hint status-error";

            return;
        }

        usernameStatus.textContent =
            "Checking username availability…";

        usernameStatus.className =
            "field-hint";

        try {
            const response = await fetch(
                `${window.AUTH_CONFIG.usernameCheckUrl}?username=${encodeURIComponent(username)}`
            );

            const result =
                await response.json();

            usernameIsAvailable =
                Boolean(result.available);

            usernameStatus.textContent =
                result.message;

            usernameStatus.className =
                result.available
                    ? "field-hint status-success"
                    : "field-hint status-error";

            usernameInput.setCustomValidity(
                result.available
                    ? ""
                    : result.message
            );
        } catch {
            usernameStatus.textContent =
                "Username availability could not be checked.";

            usernameStatus.className =
                "field-hint status-error";
        }
    }

    usernameInput.addEventListener(
        "input",
        () => {
            usernameInput.setCustomValidity("");

            usernameIsAvailable = false;

            updateUsernamePreview();

            window.clearTimeout(
                usernameCheckTimer
            );

            usernameCheckTimer =
                window.setTimeout(
                    checkUsernameAvailability,
                    450
                );
        }
    );

    firstNameInput.addEventListener(
        "input",
        updateUsernamePreview
    );

    generateUsernameButton.addEventListener(
        "click",
        async () => {
            const firstName =
                firstNameInput.value.trim();

            const surname =
                surnameInput.value.trim();

            if (!firstName || !surname) {
                usernameStatus.textContent =
                    "Enter your first name and surname first.";

                usernameStatus.className =
                    "field-hint status-error";

                return;
            }

            generateUsernameButton.disabled = true;
            generateUsernameButton.textContent =
                "Generating…";

            try {
                const response = await fetch(
                    `${window.AUTH_CONFIG.usernameGenerateUrl}?first_name=${encodeURIComponent(firstName)}&surname=${encodeURIComponent(surname)}`
                );

                const result =
                    await response.json();

                if (result.username) {
                    usernameInput.value =
                        result.username;

                    updateUsernamePreview();

                    await checkUsernameAvailability();
                }
            } catch {
                usernameStatus.textContent =
                    "A username could not be generated.";

                usernameStatus.className =
                    "field-hint status-error";
            } finally {
                generateUsernameButton.disabled = false;
                generateUsernameButton.textContent =
                    "Generate";
            }
        }
    );

    function updatePasswordStrength() {
        const password =
            passwordInput.value;

        const checks = {
            length: password.length >= 10,
            uppercase: /[A-Z]/.test(password),
            lowercase: /[a-z]/.test(password),
            number: /\d/.test(password),
            matching:
                password.length > 0 &&
                password === confirmPasswordInput.value
        };

        Object.entries(checks).forEach(
            ([rule, valid]) => {
                const element =
                    document.querySelector(
                        `[data-rule="${rule}"]`
                    );

                element?.classList.toggle(
                    "valid",
                    valid
                );
            }
        );

        const strength =
            Object.values(checks)
                .filter(Boolean)
                .length;

        const strengthPercentage =
            (strength / 5) * 100;

        passwordStrengthFill.style.width =
            `${strengthPercentage}%`;

        let label = "Weak";
        let color = "var(--danger)";

        if (strength >= 3) {
            label = "Medium";
            color = "#e58b19";
        }

        if (strength >= 5) {
            label = "Strong";
            color = "var(--success)";
        }

        if (!password.length) {
            label = "Not entered";
        }

        passwordStrengthLabel.textContent =
            label;

        passwordStrengthFill.style.background =
            color;

        confirmPasswordInput.setCustomValidity(
            confirmPasswordInput.value &&
            password !== confirmPasswordInput.value
                ? "Passwords do not match."
                : ""
        );
    }

    passwordInput.addEventListener(
        "input",
        updatePasswordStrength
    );

    confirmPasswordInput.addEventListener(
        "input",
        updatePasswordStrength
    );

    registrationForm.addEventListener(
        "submit",
        event => {
            if (!validateCurrentStep()) {
                event.preventDefault();
                return;
            }

            createAccountButton.disabled = true;

            createAccountButton.innerHTML =
                "<span>Creating secure account…</span>";
        }
    );

    showStep(0);
}

const loginForm =
    document.getElementById("loginForm");

if (loginForm) {
    const loginButton =
        document.getElementById("loginButton");

    loginForm.addEventListener(
        "submit",
        event => {
            if (!loginForm.checkValidity()) {
                event.preventDefault();
                loginForm.reportValidity();
                return;
            }

            loginButton.disabled = true;

            loginButton.innerHTML =
                "<span>Signing you in…</span>";
        }
    );
}
