"""Compilacion automatizada multiplataforma de FixnerLauncher.

Objetivos soportados:
  - windows : Ejecutable PyInstaller + instalador Inno Setup (FixnerLauncher_Setup.exe)
  - macos   : Bundle .app solo Intel (x86_64) + imagen .dmg
  - linux   : Bundle PyInstaller + AppImage (x86_64)
  - all     : Compila el objetivo nativo actual (y opcionalmente dispara CI para los 3)

Nota: PyInstaller no compila de forma cruzada entre sistemas operativos. Para generar
los 3 binarios en una sola ejecucion desde cualquier SO (Windows, macOS o Linux), usa
``python build.py --ci`` (requiere GitHub CLI ``gh`` y .github/workflows/build.yml).
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import struct
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VERSION_FILE = ROOT / "VERSION"
ICON_ICO = ROOT / "assets" / "fixner.ico"
INSTALLER_ISS = ROOT / "installer.iss"
DEFAULT_OUTPUT_DIR = ROOT / "artifacts"
BUILD_WORK_DIR = ROOT / "build"
DIST_DIR = ROOT / "dist"
TOOLS_DIR = BUILD_WORK_DIR / "tools"
WORKFLOW_FILE = "build.yml"

APPIMAGETOOL_URL = (
    "https://github.com/AppImage/appimagetool/releases/download/continuous/"
    "appimagetool-x86_64.AppImage"
)


def read_version() -> str:
    if VERSION_FILE.exists():
        text = VERSION_FILE.read_text(encoding="utf-8").strip()
        if text:
            return text
    return "0.0.0"


def host_target() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("linux"):
        return "linux"
    raise RuntimeError(f"Sistema operativo no soportado: {sys.platform}")


def run_cmd(
    cmd: list[str],
    *,
    env: dict[str, str] | None = None,
    cwd: Path = ROOT,
    capture: bool = False,
) -> subprocess.CompletedProcess[str]:
    print(f"[build] > {' '.join(cmd)}")
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        check=True,
        text=True,
        capture_output=capture,
    )


def extract_pngs_from_ico(ico_path: Path) -> dict[int, bytes]:
    """Extrae las imagenes PNG embebidas en un archivo .ico (sin dependencias externas)."""
    data = ico_path.read_bytes()
    if len(data) < 6:
        raise ValueError(f"ICO invalido: {ico_path}")
    reserved, img_type, count = struct.unpack_from("<HHH", data, 0)
    if reserved != 0 or img_type != 1:
        raise ValueError(f"Cabecera ICO no soportada: {ico_path}")

    pngs: dict[int, bytes] = {}
    for index in range(count):
        width, height, _colors, _res, _planes, _bpp, size, offset = struct.unpack_from(
            "<BBBBHHII", data, 6 + index * 16
        )
        size_px = width or 256
        payload = data[offset : offset + size]
        if payload.startswith(b"\x89PNG\r\n\x1a\n"):
            pngs[size_px] = payload
    return pngs


def export_png_icon(ico_path: Path, output_png: Path, preferred_size: int = 256) -> Path:
    """Exporta un PNG desde assets/fixner.ico para Linux AppImage / escritorio."""
    pngs = extract_pngs_from_ico(ico_path)
    if not pngs:
        raise RuntimeError(f"No se encontraron imagenes PNG embebidas en {ico_path}")
    size = preferred_size if preferred_size in pngs else max(pngs)
    output_png.parent.mkdir(parents=True, exist_ok=True)
    output_png.write_bytes(pngs[size])
    return output_png


def export_icns_icon(ico_path: Path, output_icns: Path) -> Path:
    """Genera un .icns valido directamente desde los PNG del .ico (sin iconutil ni Pillow)."""
    pngs = extract_pngs_from_ico(ico_path)
    if not pngs:
        raise RuntimeError(f"No se encontraron imagenes PNG embebidas en {ico_path}")

    # OSTypes PNG modernos soportados por macOS (10.7+)
    entries = [
        (b"icp4", 16),   # 16x16
        (b"icp5", 32),   # 32x32
        (b"icp6", 64),   # 64x64
        (b"ic07", 128),  # 128x128
        (b"ic08", 256),  # 256x256
        (b"ic09", 512),  # 512x512 (si existe)
        (b"ic10", 1024), # 512x512@2x (si existe)
        (b"ic11", 32),   # 16x16@2x
        (b"ic12", 64),   # 32x32@2x
        (b"ic13", 256),  # 128x128@2x
        (b"ic14", 512),  # 256x256@2x (si existe)
    ]
    chunks: list[bytes] = []
    for ostype, px in entries:
        payload = pngs.get(px)
        if payload:
            chunks.append(ostype + struct.pack(">I", 8 + len(payload)) + payload)

    if not chunks:
        largest_payload = pngs[max(pngs)]
        chunks.append(b"ic08" + struct.pack(">I", 8 + len(largest_payload)) + largest_payload)

    body = b"".join(chunks)
    output_icns.parent.mkdir(parents=True, exist_ok=True)
    output_icns.write_bytes(b"icns" + struct.pack(">I", 8 + len(body)) + body)
    return output_icns


def ensure_pyinstaller() -> list[str]:
    check = subprocess.run(
        [sys.executable, "-c", "import PyInstaller"],
        capture_output=True,
        text=True,
    )
    if check.returncode == 0:
        return [sys.executable, "-m", "PyInstaller"]
    raise RuntimeError(
        "PyInstaller no esta instalado en este entorno Python. "
        f"Instalalo con: {sys.executable} -m pip install pyinstaller"
    )


def pyinstaller_common_args(target: str) -> list[str]:
    sep = os.pathsep
    data_entries = [
        (ROOT / "VERSION", "."),
        (ROOT / "assets" / "fixner.ico", "assets"),
        (ROOT / "assets" / "Minecraft.ttf", "assets"),
        (ROOT / "src" / "ui" / "styles.qss", "src/ui"),
        (ROOT / "launcherb.jpg", "."),
        (ROOT / "LICENSE.txt", "."),
    ]
    args = [
        "--noconfirm",
        "--clean",
        "--onedir",
        "--name",
        "FixnerLauncher",
        "--distpath",
        str(DIST_DIR),
        "--workpath",
        str(BUILD_WORK_DIR / f"pyinstaller-{target}"),
        "--specpath",
        str(BUILD_WORK_DIR / f"spec-{target}"),
    ]

    for src, dst in data_entries:
        if src.exists():
            args.extend(["--add-data", f"{src}{sep}{dst}"])

    hidden_imports = [
        "certifi",
        "bs4",
        "psutil",
        "keyring",
        "keyring.backends.chainer",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtNetwork",
        "utils.ssl_utils",
        "core.discord_rpc",
    ]
    if target == "windows":
        hidden_imports.append("keyring.backends.Windows")
    elif target == "macos":
        hidden_imports.append("keyring.backends.macOS")
    elif target == "linux":
        hidden_imports.append("keyring.backends.SecretService")

    for module in hidden_imports:
        args.extend(["--hidden-import", module])

    args.extend(["--collect-data", "certifi"])
    args.extend(["--collect-submodules", "minecraft_launcher_lib"])
    return args


def clean_build_dirs() -> None:
    for path in (BUILD_WORK_DIR, DIST_DIR, ROOT / "installer_output"):
        if path.exists():
            print(f"[build] Limpiando {path}...")
            shutil.rmtree(path, ignore_errors=True)


def find_iscc() -> str | None:
    found = shutil.which("ISCC") or shutil.which("ISCC.exe")
    if found:
        return found
    candidates = [
        Path(r"C:\Program Files\Inno Setup 7\ISCC.exe"),
        Path(r"C:\Program Files (x86)\Inno Setup 7\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return None


def make_zip(source_path: Path, zip_path: Path) -> Path:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(source_path.rglob("*")):
            if file_path.is_file():
                arcname = file_path.relative_to(source_path.parent)
                zf.write(file_path, arcname)
    return zip_path


def build_windows(output_dir: Path, version: str, skip_installer: bool = False) -> Path:
    if host_target() != "windows":
        raise RuntimeError(
            "El objetivo 'windows' requiere ejecutarse en Windows (PyInstaller no compila de forma cruzada)."
        )
    pyi = ensure_pyinstaller()
    args = pyi + pyinstaller_common_args("windows") + [
        "--windowed",
        "--icon",
        str(ICON_ICO),
        str(ROOT / "main.py"),
    ]
    run_cmd(args)

    bundle_dir = DIST_DIR / "FixnerLauncher"
    exe_path = bundle_dir / "FixnerLauncher.exe"
    if not exe_path.exists():
        raise RuntimeError(f"No se genero el ejecutable esperado: {exe_path}")

    output_dir.mkdir(parents=True, exist_ok=True)
    iscc = None if skip_installer else find_iscc()
    if iscc and INSTALLER_ISS.exists():
        run_cmd([iscc, str(INSTALLER_ISS)])
        setup_exe = ROOT / "installer_output" / "FixnerLauncher_Setup.exe"
        if not setup_exe.exists():
            raise RuntimeError(f"Inno Setup no genero el instalador esperado: {setup_exe}")
        dest = output_dir / "FixnerLauncher_Setup.exe"
        shutil.copy2(setup_exe, dest)
        print(f"[build] Instalador Windows listo: {dest}")
        return dest

    if not skip_installer:
        print(
            "[build] AVISO: Inno Setup (ISCC.exe) no encontrado; empaquetando version portable .zip en su lugar."
        )
    dest = output_dir / f"FixnerLauncher-{version}-windows-x64-portable.zip"
    make_zip(bundle_dir, dest)
    print(f"[build] Paquete Windows portable listo: {dest}")
    return dest


def verify_macos_intel_binary(binary_path: Path) -> None:
    """Confirma que el binario compilado sea Intel x86_64 y no arm64/universal."""
    lipo = shutil.which("lipo")
    if lipo:
        result = run_cmd([lipo, "-archs", str(binary_path)], capture=True)
        archs = result.stdout.strip().split()
        print(f"[build] Arquitecturas en {binary_path.name}: {archs}")
        if archs != ["x86_64"]:
            raise RuntimeError(
                f"Se esperaba binario macOS solo Intel (x86_64), pero se encontro: {archs}"
            )
        return

    file_cmd = shutil.which("file")
    if file_cmd:
        result = run_cmd([file_cmd, str(binary_path)], capture=True)
        print(f"[build] {result.stdout.strip()}")
        if "x86_64" not in result.stdout or "arm64" in result.stdout:
            raise RuntimeError(
                f"El binario no es solo Intel (x86_64): {result.stdout.strip()}"
            )


def build_macos(output_dir: Path, version: str, no_dmg: bool = False) -> Path:
    if host_target() != "macos":
        raise RuntimeError(
            "El objetivo 'macos' requiere ejecutarse en macOS (PyInstaller no compila de forma cruzada)."
        )
    machine = platform.machine().lower()
    if machine not in ("x86_64", "arm64"):
        raise RuntimeError(f"Arquitectura de host macOS no reconocida: {machine}")

    pyi = ensure_pyinstaller()
    icns_path = export_icns_icon(ICON_ICO, BUILD_WORK_DIR / "icons" / "FixnerLauncher.icns")
    args = pyi + pyinstaller_common_args("macos") + [
        "--windowed",
        "--target-arch",
        "x86_64",
        "--osx-bundle-identifier",
        "com.spyflow.fixnerlauncher",
        "--icon",
        str(icns_path),
        str(ROOT / "main.py"),
    ]
    run_cmd(args)

    app_bundle = DIST_DIR / "FixnerLauncher.app"
    binary_path = app_bundle / "Contents" / "MacOS" / "FixnerLauncher"
    if not binary_path.exists():
        raise RuntimeError(f"No se genero el bundle esperado: {app_bundle}")

    verify_macos_intel_binary(binary_path)

    output_dir.mkdir(parents=True, exist_ok=True)
    hdiutil = None if no_dmg else shutil.which("hdiutil")
    if hdiutil:
        staging = BUILD_WORK_DIR / "dmg_staging"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True, exist_ok=True)
        staged_app = staging / "FixnerLauncher.app"
        ditto = shutil.which("ditto")
        if ditto:
            run_cmd([ditto, str(app_bundle), str(staged_app)])
        else:
            shutil.copytree(app_bundle, staged_app, symlinks=True)
        apps_link = staging / "Applications"
        if not apps_link.exists():
            apps_link.symlink_to("/Applications")

        dmg_path = output_dir / f"FixnerLauncher-{version}-macos-x86_64.dmg"
        if dmg_path.exists():
            dmg_path.unlink()
        run_cmd(
            [
                hdiutil,
                "create",
                "-volname",
                "FixnerLauncher",
                "-srcfolder",
                str(staging),
                "-ov",
                "-format",
                "UDZO",
                str(dmg_path),
            ]
        )
        shutil.rmtree(staging, ignore_errors=True)
        print(f"[build] DMG macOS Intel (x86_64) listo: {dmg_path}")
        return dmg_path

    zip_path = output_dir / f"FixnerLauncher-{version}-macos-x86_64.zip"
    if zip_path.exists():
        zip_path.unlink()
    ditto = shutil.which("ditto")
    if ditto:
        run_cmd([ditto, "-c", "-k", "--keepParent", str(app_bundle), str(zip_path)])
    else:
        make_zip(app_bundle, zip_path)
    print(f"[build] Paquete macOS Intel (x86_64) listo: {zip_path}")
    return zip_path


def find_or_download_appimagetool(allow_download: bool) -> Path:
    system_tool = shutil.which("appimagetool") or shutil.which("appimagetool-x86_64.AppImage")
    if system_tool:
        return Path(system_tool)

    cached_tool = TOOLS_DIR / "appimagetool-x86_64.AppImage"
    if cached_tool.exists() and os.access(cached_tool, os.X_OK):
        return cached_tool

    if not allow_download:
        raise RuntimeError(
            "No se encontro 'appimagetool'. Instalalo en PATH o ejecuta con --allow-download-tools."
        )

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from utils.ssl_utils import create_ssl_context

    TOOLS_DIR.mkdir(parents=True, exist_ok=True)
    print(f"[build] Descargando appimagetool desde {APPIMAGETOOL_URL}...")
    request = urllib.request.Request(
        APPIMAGETOOL_URL,
        headers={"User-Agent": "FixnerLauncher-Builder"},
    )
    with urllib.request.urlopen(request, timeout=60, context=create_ssl_context()) as response:
        payload = response.read()
    if not payload:
        raise RuntimeError("La descarga de appimagetool devolvio un archivo vacio.")
    cached_tool.write_bytes(payload)
    cached_tool.chmod(0o755)
    return cached_tool


def build_linux_appimage(
    output_dir: Path,
    version: str,
    allow_download_tools: bool = False,
) -> Path:
    if host_target() != "linux":
        raise RuntimeError(
            "El objetivo 'linux' requiere ejecutarse en Linux (PyInstaller no compila de forma cruzada)."
        )
    pyi = ensure_pyinstaller()
    args = pyi + pyinstaller_common_args("linux") + [str(ROOT / "main.py")]
    run_cmd(args)

    bundle_dir = DIST_DIR / "FixnerLauncher"
    exe_path = bundle_dir / "FixnerLauncher"
    if not exe_path.exists():
        raise RuntimeError(f"No se genero el binario Linux esperado: {exe_path}")

    appdir = BUILD_WORK_DIR / "AppDir"
    if appdir.exists():
        shutil.rmtree(appdir)

    lib_target = appdir / "usr" / "lib" / "FixnerLauncher"
    bin_dir = appdir / "usr" / "bin"
    icon_dir = appdir / "usr" / "share" / "icons" / "hicolor" / "256x256" / "apps"
    apps_dir = appdir / "usr" / "share" / "applications"

    lib_target.parent.mkdir(parents=True, exist_ok=True)
    bin_dir.mkdir(parents=True, exist_ok=True)
    icon_dir.mkdir(parents=True, exist_ok=True)
    apps_dir.mkdir(parents=True, exist_ok=True)

    shutil.copytree(bundle_dir, lib_target, symlinks=True)

    wrapper_path = bin_dir / "FixnerLauncher"
    wrapper_path.write_text(
        "#!/bin/sh\n"
        'SELF_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"\n'
        'exec "$SELF_DIR/../lib/FixnerLauncher/FixnerLauncher" "$@"\n',
        encoding="utf-8",
    )
    wrapper_path.chmod(0o755)

    apprun_path = appdir / "AppRun"
    apprun_path.write_text(
        "#!/bin/sh\n"
        'HERE="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"\n'
        'exec "$HERE/usr/lib/FixnerLauncher/FixnerLauncher" "$@"\n',
        encoding="utf-8",
    )
    apprun_path.chmod(0o755)

    desktop_content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=FixnerLauncher\n"
        "Comment=Launcher aislado para Minecraft Java Edition\n"
        "Exec=FixnerLauncher\n"
        "Icon=fixnerlauncher\n"
        "Categories=Game;\n"
        "Terminal=false\n"
        f"X-AppImage-Version={version}\n"
    )
    (appdir / "FixnerLauncher.desktop").write_text(desktop_content, encoding="utf-8")
    (apps_dir / "FixnerLauncher.desktop").write_text(desktop_content, encoding="utf-8")

    icon_png = export_png_icon(ICON_ICO, appdir / "fixnerlauncher.png", preferred_size=256)
    shutil.copy2(icon_png, icon_dir / "fixnerlauncher.png")

    appimagetool = find_or_download_appimagetool(allow_download=allow_download_tools)
    output_dir.mkdir(parents=True, exist_ok=True)
    appimage_path = output_dir / f"FixnerLauncher-{version}-linux-x86_64.AppImage"
    if appimage_path.exists():
        appimage_path.unlink()

    env = os.environ.copy()
    env["ARCH"] = "x86_64"
    env.setdefault("APPIMAGE_EXTRACT_AND_RUN", "1")
    run_cmd([str(appimagetool), str(appdir), str(appimage_path)], env=env)
    appimage_path.chmod(0o755)
    print(f"[build] AppImage Linux listo: {appimage_path}")
    return appimage_path


def trigger_ci_and_download(output_dir: Path, ref: str | None = None) -> None:
    """Dispara el workflow de GitHub Actions para los 3 SO y descarga todo en artifacts/."""
    gh = shutil.which("gh")
    if not gh:
        raise RuntimeError(
            "No se encontro GitHub CLI ('gh'). Instalalo desde https://cli.github.com/ e inicia sesion con 'gh auth login'."
        )

    cmd = [gh, "workflow", "run", WORKFLOW_FILE]
    if ref:
        cmd.extend(["--ref", ref])
    run_cmd(cmd)

    # Localiza el run recien creado
    import json
    import time

    time.sleep(3)
    list_result = run_cmd(
        [
            gh,
            "run",
            "list",
            "--workflow",
            WORKFLOW_FILE,
            "--limit",
            "1",
            "--json",
            "databaseId,status,url",
        ],
        capture=True,
    )
    runs = json.loads(list_result.stdout or "[]")
    if not runs:
        raise RuntimeError("No se pudo localizar el workflow recien iniciado en GitHub Actions.")
    run_id = str(runs[0]["databaseId"])
    print(f"[build] Siguiendo workflow run #{run_id}: {runs[0].get('url', '')}")

    run_cmd([gh, "run", "watch", run_id, "--exit-status"])

    output_dir.mkdir(parents=True, exist_ok=True)
    run_cmd(
        [
            gh,
            "run",
            "download",
            run_id,
            "--name",
            "FixnerLauncher-all-platforms",
            "--dir",
            str(output_dir),
        ]
    )
    print(f"[build] Artefactos de los 3 sistemas descargados en: {output_dir}")


def check_environment() -> None:
    current = host_target()
    version = read_version()
    print(f"FixnerLauncher v{version}")
    print(f"SO actual: {current} ({platform.machine()})")
    print(f"Python: {sys.executable} ({platform.python_version()})")

    pyi_ok = (
        subprocess.run(
            [sys.executable, "-c", "import PyInstaller"],
            capture_output=True,
        ).returncode
        == 0
    )
    print(f"  - PyInstaller: {'OK' if pyi_ok else 'FALTA (pip install pyinstaller)'}")

    if current == "windows":
        iscc = find_iscc()
        print(f"  - Inno Setup (ISCC.exe): {iscc or 'NO ENCONTRADO (usara .zip portable)'}")
    elif current == "macos":
        print(f"  - hdiutil: {shutil.which('hdiutil') or 'NO ENCONTRADO (usara .zip)'}")
        print(f"  - lipo: {shutil.which('lipo') or 'NO ENCONTRADO'}")
    elif current == "linux":
        tool = shutil.which("appimagetool") or (
            str(TOOLS_DIR / "appimagetool-x86_64.AppImage")
            if (TOOLS_DIR / "appimagetool-x86_64.AppImage").exists()
            else None
        )
        print(
            f"  - appimagetool: {tool or 'NO ENCONTRADO (usa --allow-download-tools)'}"
        )

    print(f"  - GitHub CLI (gh) para --ci: {shutil.which('gh') or 'NO ENCONTRADO'}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compila FixnerLauncher para Windows, macOS (Intel x86_64) y Linux (AppImage)."
    )
    parser.add_argument(
        "--target",
        choices=("auto", "windows", "macos", "linux", "all"),
        default="auto",
        help="Objetivo a compilar (por defecto: 'auto', el SO actual).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Carpeta destino donde se guardan los paquetes compilados (default: artifacts/).",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Limpia build/, dist/ e installer_output/ antes de compilar.",
    )
    parser.add_argument(
        "--skip-installer",
        action="store_true",
        help="En Windows, genera solo .zip portable y omite Inno Setup.",
    )
    parser.add_argument(
        "--no-dmg",
        action="store_true",
        help="En macOS, genera solo .zip en vez de .dmg.",
    )
    parser.add_argument(
        "--allow-download-tools",
        action="store_true",
        help="En Linux, permite descargar appimagetool automaticamente si no esta en PATH.",
    )
    parser.add_argument(
        "--ci",
        action="store_true",
        help="Ejecuta el workflow de GitHub Actions para compilar los 3 SO y descarga todo a artifacts/.",
    )
    parser.add_argument(
        "--ref",
        default=None,
        help="Rama o tag opcional al usar --ci.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verifica herramientas disponibles sin compilar.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if args.check:
        check_environment()
        return 0

    output_dir = args.output_dir.resolve()
    version = read_version()

    try:
        if args.ci:
            trigger_ci_and_download(output_dir, ref=args.ref)
            return 0

        if args.clean:
            clean_build_dirs()

        current = host_target()
        target = current if args.target == "auto" else args.target

        if target == "all":
            print(
                f"[build] Compilando objetivo nativo '{current}' en {output_dir} "
                f"(FixnerLauncher v{version})..."
            )
            _build_single(current, output_dir, version, args)
            others = [name for name in ("windows", "macos", "linux") if name != current]
            print(
                "\n[build] Nota: PyInstaller no soporta compilacion cruzada local para: "
                + ", ".join(others)
                + ".\n"
                "[build] Para compilar los 3 sistemas operativos automaticamente en una sola carpeta "
                f"({output_dir}), ejecuta:\n"
                "    python build.py --ci\n"
                "  (o haz push de un tag v* para disparar .github/workflows/build.yml)."
            )
            return 0

        _build_single(target, output_dir, version, args)
        return 0
    except Exception as exc:
        print(f"[build] ERROR: {exc}", file=sys.stderr)
        return 1


def _build_single(
    target: str,
    output_dir: Path,
    version: str,
    args: argparse.Namespace,
) -> Path:
    if target == "windows":
        return build_windows(output_dir, version, skip_installer=args.skip_installer)
    if target == "macos":
        return build_macos(output_dir, version, no_dmg=args.no_dmg)
    if target == "linux":
        return build_linux_appimage(
            output_dir,
            version,
            allow_download_tools=args.allow_download_tools,
        )
    raise ValueError(f"Objetivo no soportado: {target}")


if __name__ == "__main__":
    raise SystemExit(main())
