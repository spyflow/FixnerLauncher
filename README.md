# FixnerLauncher

**FixnerLauncher** es un lanzador ligero, rápido y completamente aislado para **Minecraft: Java Edition**, desarrollado en Python con **PySide6 (Qt6)**.
Permite gestionar e iniciar instalaciones **Vanilla**, **OptiFine**, **Sodium (Fabric)** y la variante experimental **Dosium (Fabric)** sin interferir con la carpeta `.minecraft` oficial, gestionando automáticamente el runtime de Java adecuado para cada generación del juego (desde Java 8 hasta Java 25).

---

## Características principales

- **Directorio 100 % aislado (`%APPDATA%\.fixnerlauncher`)**:
  No modifica ni ensucia `%APPDATA%\.minecraft`. Tus mundos, capturas, opciones y servidores se comparten entre versiones dentro del entorno de FixnerLauncher.
- **Tres variantes integradas**:
  - **Vanilla**: Descarga directa desde los manifiestos oficiales de Mojang.
  - **OptiFine**: Descarga e instalación desatendida (incluyendo soporte nativo para versiones clásicas como `1.8.9` y modernas).
  - **Sodium (Fabric)**: Instala automáticamente el perfil de **Fabric Loader**, sus librerías Maven y el mod **Sodium** desde Modrinth en una carpeta de mods exclusiva por versión (`mods/<version_mc>/`), permitiendo coexistir múltiples versiones de Minecraft con mods sin conflictos (`-Dfabric.addMods`).
- **Variante experimental**:
  - **Dosium (Fabric)**: Implementación optimizada experimental exclusiva para **Minecraft 1.20.4**. Obtiene automáticamente el mod desde los *releases* oficiales de GitHub ([spyflow/Dosium](https://github.com/spyflow/Dosium/releases/latest)) junto a su dependencia obligatoria **Fabric API** desde Modrinth. Sus mods se gestionan de forma totalmente aislada en `mods/<version>.dosium/` mediante `-Dfabric.addMods`, permitiendo su coexistencia independiente junto a Sodium en la misma versión base (1.20.4) sin mezclar archivos ni alterar perfiles al desinstalar. Incluye advertencias visuales de estabilidad previa instalación.
- **Gestión automática de Java (Mojang Runtimes)**:
  Detecta el componente exacto requerido por cada versión (`jre-legacy` / Java 8, `java-runtime-alpha` / Java 16, `java-runtime-gamma` / Java 17, `java-runtime-delta` / Java 21 y `java-runtime-epsilon` / Java 25) y lo descarga automáticamente si no está presente.
- **Autenticación Microsoft (Online) y Modo Offline**:
  - Inicio de sesión oficial mediante flujo OAuth2 -> Xbox Live -> XSTS -> Minecraft Services.
  - **Seguridad de credenciales**: Tanto el `access_token` como el `refresh_token` se almacenan cifrados en el **Administrador de credenciales de Windows** (`keyring` / DPAPI), nunca en texto plano en disco.
  - Renovación automática de sesión cuando el JWT expira y soporte inmediato para perfiles **Offline**.
- **Bandeja del sistema y control de ciclo de vida**:
  - Liberación de memoria de la interfaz al iniciar el juego.
  - Reapertura automática opcional al cerrar Minecraft y captura detallada de reportes en caso de cierre inesperado (*crash report*).

---

## Estructura del proyecto

```text
FixnerLauncher/
├── assets/                 # Iconos (.ico) y tipografía (Minecraft.ttf)
├── config/
│   └── settings.py         # Rutas aisladas, versión única y constantes globales
├── core/
│   ├── auth_manager.py     # Autenticación OAuth2 Microsoft, keyring y perfiles offline
│   ├── dosium_manager.py   # Descarga de GitHub Releases (Dosium) y Fabric API aislada
│   ├── java_manager.py     # Selección e instalación de runtimes Java de Mojang
│   ├── minecraft_manager.py# Instalación y lanzamiento de versiones y librerías
│   ├── optifine_manager.py # Catálogo, extracción e instalación de OptiFine
│   ├── runner.py           # Fachada de ejecución para Vanilla, OptiFine, Sodium y Dosium
│   └── sodium_manager.py   # Integración con Fabric Meta API, Modrinth (Sodium) y Fabric API
├── src/
│   ├── controller.py       # Controlador principal, System Tray y monitor de proceso
│   ├── ui/
│   │   ├── main_window.py  # Ventana principal y diálogos Qt6
│   │   └── styles.qss      # Hoja de estilos visual del launcher
│   └── workers/
│       └── tasks.py        # Hilos de trabajo asíncronos (QThread)
├── utils/
│   └── logger.py           # Configuración de logs rotativos
├── VERSION                 # Archivo único de versión (ej. 0.3.1)
├── installer.iss           # Script de empaquetado para Inno Setup
├── LICENSE.txt             # Términos de uso y avisos legales
└── main.py                 # Punto de entrada (GUI y CLI)
```

---

## Requisitos e instalación (Desarrollo)

1. **Python 3.11+** en Windows.
2. Instalar dependencias:
   ```powershell
   pip install -r requirements.txt
   ```
3. Ejecutar la interfaz gráfica:
   ```powershell
   python main.py
   ```

---

## Uso por línea de comandos (CLI)

Además de la interfaz gráfica (`python main.py` o `python main.py gui`), FixnerLauncher incluye comandos directos:

```powershell
# Ver versión actual del launcher
python main.py --version

# Listar versiones release de Minecraft disponibles
python main.py list

# Instalar una versión Vanilla
python main.py install 1.20.4

# Listar e instalar OptiFine para una versión base
python main.py optifine-list 1.8.9
python main.py optifine-install 1.8.9 --index 0

# Listar e instalar Sodium (Fabric) aislado en mods/<version>/
python main.py sodium-list 1.20.4
python main.py sodium-install 1.20.4 --index 0

# Lanzar una versión instalada (Vanilla, OptiFine o Sodium)
python main.py launch 1.20.4 --variant Sodium --username Player --memory 4096
```

---

## Compilación y creación del instalador

El proyecto incluye [`build.py`](build.py) (ejecutable desde Windows, macOS o Linux) y el workflow [`.github/workflows/build.yml`](.github/workflows/build.yml). Todos los paquetes finales se guardan en la carpeta `artifacts/` (ignorada en Git).

1. **Verificar herramientas disponibles en tu sistema**:
   ```bash
   python build.py --check
   ```

2. **Compilar para el sistema operativo actual**:
   ```bash
   python build.py --clean
   ```
   - **Windows**: `artifacts/FixnerLauncher_Setup.exe` (via PyInstaller + `installer.iss`; si Inno Setup no está instalado, genera un `.zip` portable).
   - **macOS (Intel `x86_64`)**: `artifacts/FixnerLauncher-<version>-macos-x86_64.dmg` (verifica que el binario sea exclusivamente `x86_64`).
   - **Linux (`x86_64` AppImage)**: `artifacts/FixnerLauncher-<version>-linux-x86_64.AppImage` (añade `--allow-download-tools` si no tienes `appimagetool` en `PATH`).

3. **Automatizar los 3 sistemas operativos en `artifacts/` desde cualquier SO**:
   Como PyInstaller no compila de forma cruzada entre sistemas operativos, el workflow de GitHub Actions compila los 3 objetivos en paralelo en runners nativos (`windows-latest`, `macos-15-intel`, `ubuntu-22.04`) y los reúne en `artifacts/`:
   ```bash
   # Dispara el workflow y descarga los 3 artefactos a ./artifacts/ (requiere GitHub CLI `gh`)
   python build.py --ci
   ```
   También se ejecuta automáticamente al hacer push de un tag `v*` y adjunta los 3 instaladores al GitHub Release.

---

## Aviso legal

* **Autor**: Spyflow.
* **No afiliación**: Este proyecto es una herramienta independiente y **no es un producto oficial de Minecraft**, ni está aprobado ni asociado con **Mojang AB** ni **Microsoft Corporation**.
