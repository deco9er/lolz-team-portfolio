"""XPath-селекторы страниц Claude (несколько вариантов на каждый шаг)."""

COOKIE_ACCEPT = [
    "//button[contains(., 'Accept all')]",
    "//button[contains(., 'Accept All')]",
    "//button[contains(., 'Принять все')]",
    "//button[contains(., 'Allow all')]",
    "//button[contains(., 'I agree')]",
]

EMAIL_ENTRY = [
    "//button[contains(., 'Continue with email')]",
    "//button[contains(., 'Continue with Email')]",
    "//button[contains(., 'Log in with email')]",
    "//a[contains(., 'Continue with email')]",
    "//button[contains(., 'Продолжить с')]",
    "//button[contains(., 'Войти по почте')]",
]

EMAIL_INPUT = [
    "//input[@type='email']",
    "//input[@name='email']",
    "//input[@autocomplete='email']",
    "//input[contains(@placeholder, 'email') or contains(@placeholder, 'Email')]",
    "//input[contains(translate(@placeholder,'EMAIL','email'), 'mail')]",
    "//input[contains(@placeholder, 'Введите')]",
    "//form//input[@type='text']",
    "/html/body/div[2]/div/div[1]/main/div[1]/div/div[2]/div/div[1]/div/form/input",
]

SUBMIT = [
    "//form//button[@type='submit']",
    "//button[@type='submit']",
    "//button[contains(., 'Continue') or contains(., 'Продолжить') or contains(., 'Next') or contains(., 'Далее')]",
    "//form//button",
    "/html/body/div[2]/div/div[1]/main/div[1]/div/div[2]/div/div[1]/div/form/button",
]

TURNSTILE_IFRAMES = [
    "//iframe[contains(@src, 'challenges.cloudflare.com')]",
    "//iframe[contains(@title, 'Cloudflare')]",
    "//iframe[contains(@title, 'challenge')]",
]

# Признаки страницы подтверждения входа / выбора возраста.
VERIFICATION_MARKERS = [
    "//label[contains(., 'year') or contains(., 'Year')]",
    "//*[contains(text(), 'Confirm your age')]",
    "//*[contains(text(), 'Confirm you are 18')]",
    "//*[contains(text(), 'How old are you')]",
    "//*[contains(text(), 'Log in to Claude')]",
    "/html/body/main/div/div/form/div/label[2]/div/div",
]

PHONE_CHECKBOX = [
    "//input[@type='checkbox']",
    "//input[contains(@name, 'phone')]",
    "/html/body/main/div/div/form/div[1]/div/div/input",
    "/html/body/main/div/div/form/div/label[2]/div/div/input",
]

VERIFICATION_CONTINUE = [
    "//form//button[@type='submit']",
    "//button[contains(., 'Continue') or contains(., 'Продолжить')]",
    "/html/body/main/div/div/form/div/button",
]
