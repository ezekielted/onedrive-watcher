# OneDrive Watcher

A Python application that monitors a specific OneDrive folder for changes and performs actions based on file system events. It runs in the system tray and starts automatically with Windows.

## Prerequisites

- Python 3.x
- pip (Python package installer)

## Setup

1.  **Clone the repository:**
    ```bash
    git clone https://github.com/ezekielted/onedrive-watcher.git
    cd onedrive-watcher
    ```

2.  **Create a virtual environment:**
    ```bash
    python -m venv venv
    ```

3.  **Activate the virtual environment:**
    - On Windows:
        ```bash
        venv\Scripts\activate
        ```

4.  **Install dependencies:**
    ```bash
    pip install -r requirements.txt
    ```

5.  **Configure Environment Variables:**
    - Copy `.env.example` to a new file named `.env`.
    - Open `.env` and fill in the required configuration values (MQTT settings, Webhook URL, etc.).

## Building the Executable

This project uses `PyInstaller` to create a standalone executable.

1.  Ensure you are in the project root with your virtual environment activated.
2.  Run the build command:
    ```bash
    pyinstaller OneDriveWatcher.spec
    ```
3.  The executable will be created in the `dist` folder: `dist/OneDriveWatcher.exe`.

## Installation & Usage

1.  **Run the Application:**
    - Double-click `OneDriveWatcher.exe` (generated in the `dist` folder or provided separately).
    - On the first run, it may ask you to select the OneDrive folder you want to watch.

2.  **System Tray:**
    - The application runs in the background. Look for the icon in your system tray (near the clock).
    - Right-click the icon to verify it's running or to Quit.

3.  **Startup:**
    - The application automatically adds itself to your Windows startup registry, so it will launch every time you log in.

## Troubleshooting

### Windows Defender / Antivirus Warning
> [!WARNING]
> Since this application is not digitally signed with a trusted certificate, Windows Defender or other antivirus software may flag the `.exe` as unknown or potentially unsafe during installation or execution.

**If you see a "Windows protected your PC" popup:**
1.  Click **More info**.
2.  Click **Run anyway**.

You may also need to add an exclusion for the application or its folder in your antivirus settings if it continues to be blocked.
