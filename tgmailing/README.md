# TgMailing

Окно для работы с личными диалогами Telegram под Windows. Оператор выбирает получателей из собственных авторизованных сессий, проверяет текст и подтверждает отправку. Для рассылки выбирайте контакты, согласившиеся получать сообщения.

[Скачать TgMailing для Windows x64](https://github.com/deco9er/lolz-team-portfolio/releases/download/tgmailing-2026-11-29/TgMailing-Windows-x64.zip). Распакуйте архив и запустите `TgMailing.exe`.

## Запуск из исходников

В папке проекта выполните команды в PowerShell с установленным Python 3.10 x64.

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python app.py
```

Выберите файлы сессий Telethon или Pyrogram, введите свои API ID и API Hash и нажмите «Сканировать». На вкладке «Получатели» выделите нужные строки. Перед отправкой программа покажет текст и список адресатов.

## Как устроена очередь

Состояние очереди хранится в SQLite в каталоге `%LOCALAPPDATA%\ClientMailTG`. На вкладке «Отчёт» можно посмотреть состояние каждой отправки, продолжить очередь и выгрузить CSV.

- [discovery.py](tgmail/discovery.py) собирает контакты и личные диалоги.
- [delivery.py](tgmail/delivery.py) обрабатывает очередь и ограничения Telegram.
- [test_app.py](test_app.py) проверяет работу с сессиями и отправкой на тестовых данных.

Для запуска тестов выполните `.\.venv\Scripts\python -m unittest -v`. Для сборки Windows-приложения запустите `.\build.ps1`. Готовый файл появится в `dist\TgMailing.exe`.
