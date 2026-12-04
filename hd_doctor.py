import json
import shutil
import subprocess
import threading
import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk


def run_cmd(args: list[str]) -> tuple[int, str]:
    proc = subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def format_bytes(size_bytes: int | float | None) -> str:
    if not size_bytes or size_bytes <= 0:
        return "Tamanho N/D"
    val = float(size_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} {unit}"
        val /= 1024.0
    return f"{val:.1f} TB"


def list_volumes() -> list[dict]:
    ps_cmd = (
        "$vols = Get-Partition | Where-Object { $_.DriveLetter } | ForEach-Object { "
        "  $disk = Get-Disk -Number $_.DiskNumber -ErrorAction SilentlyContinue; "
        "  [PSCustomObject]@{ "
        "    DriveLetter = [string]$_.DriveLetter; "
        "    DiskNumber  = $_.DiskNumber; "
        "    DiskName    = if ($disk) { $disk.FriendlyName } else { 'Disco Desconhecido' }; "
        "    DiskSize    = if ($disk) { [int64]$disk.Size } else { [int64]$_.Size }; "
        "    PartSize    = [int64]$_.Size "
        "  } "
        "}; "
        "$vols | Sort-Object DriveLetter | ConvertTo-Json -Compress"
    )
    _, out = run_cmd(["powershell", "-NoProfile", "-Command", ps_cmd])
    raw = out.strip()
    if not raw:
        return []
    try:
        data = json.loads(raw)
        return data if isinstance(data, list) else [data]
    except json.JSONDecodeError:
        return []


def get_smart_info(drive_letter: str) -> str:
    if shutil.which("smartctl"):
        code, out = run_cmd(["smartctl", "-a", f"\\\\.\\{drive_letter}:"])
        if out.strip():
            return out

    ps_cmd = (
        "Get-PhysicalDisk | Select-Object DeviceId,FriendlyName,MediaType,BusType,HealthStatus,OperationalStatus,Size | Format-Table -AutoSize; "
        "Get-PhysicalDisk | ForEach-Object { "
        "  $rel = Get-StorageReliabilityCounter -PhysicalDisk $_ -ErrorAction SilentlyContinue; "
        "  if ($rel) { $rel | Select-Object DeviceId,Temperature,Wear,ReadErrorsTotal,WriteErrorsTotal,ReadErrorsUncorrected,WriteErrorsUncorrected | Format-Table -AutoSize } "
        "}"
    )
    _, out = run_cmd(["powershell", "-NoProfile", "-Command", ps_cmd])
    return out.strip() if out.strip() else "Não foi possível obter dados SMART/Reliability."


def run_chkdsk(drive_letter: str, repair: bool) -> str:
    args = ["chkdsk", f"{drive_letter}:"]
    if repair:
        args.extend(["/f", "/r"])
    _, out = run_cmd(args)
    return out.strip()


class HDDoctorApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("HD Doctor — Diagnóstico SMART & Setores (Windows 11)")
        self.geometry("920x600")
        self.drive_map: dict[str, str] = {}

        top = ttk.Frame(self, padding=10)
        top.pack(fill=tk.X)

        ttk.Label(top, text="Unidade:").pack(side=tk.LEFT)

        self.combo_var = tk.StringVar()
        self.drive_combo = ttk.Combobox(
            top, textvariable=self.combo_var, width=48, state="readonly"
        )
        self.drive_combo.pack(side=tk.LEFT, padx=(6, 6))

        self.btn_refresh = ttk.Button(
            top, text="Atualizar", command=self.refresh_drives
        )
        self.btn_refresh.pack(side=tk.LEFT, padx=(0, 10))

        self.btn_smart = ttk.Button(top, text="Ler SMART", command=self.on_smart)
        self.btn_smart.pack(side=tk.LEFT, padx=3)

        self.btn_scan = ttk.Button(
            top, text="Analisar Setores", command=lambda: self.on_chkdsk(False)
        )
        self.btn_scan.pack(side=tk.LEFT, padx=3)

        self.btn_repair = ttk.Button(
            top, text="Corrigir Setores (/f /r)", command=lambda: self.on_chkdsk(True)
        )
        self.btn_repair.pack(side=tk.LEFT, padx=3)

        self.output = scrolledtext.ScrolledText(
            self, wrap=tk.WORD, font=("Consolas", 10), padx=10, pady=10
        )
        self.output.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))

        self.refresh_drives()

    def refresh_drives(self):
        vols = list_volumes()
        self.drive_map.clear()
        labels = []

        for v in vols:
            letter = str(v.get("DriveLetter", "")).strip().upper()
            if not letter:
                continue
            disk_name = str(v.get("DiskName", "Disco")).strip()
            disk_size_str = format_bytes(v.get("DiskSize"))
            part_size_str = format_bytes(v.get("PartSize"))
            label = f"{letter}: — {disk_name} ({disk_size_str} total | part. {part_size_str})"
            self.drive_map[label] = letter
            labels.append(label)

        self.drive_combo["values"] = labels
        if labels:
            self.drive_combo.current(0)
        else:
            self.combo_var.set("Nenhuma unidade encontrada")

    def _set_buttons_state(self, enabled: bool):
        state = tk.NORMAL if enabled else tk.DISABLED
        for btn in (self.btn_refresh, self.btn_smart, self.btn_scan, self.btn_repair):
            btn.configure(state=state)
        self.drive_combo.configure(state="readonly" if enabled else tk.DISABLED)

    def append_log(self, title: str, content: str):
        self.output.insert(tk.END, f"=== {title} ===\n{content}\n\n")
        self.output.see(tk.END)

    def _selected_drive(self) -> str:
        sel = self.combo_var.get().strip()
        letter = self.drive_map.get(sel, "")
        if not letter:
            messagebox.showwarning(
                "Unidade não selecionada",
                "Selecione uma unidade válida na lista ou clique em Atualizar.",
            )
            return ""
        return letter

    def _run_worker(self, start_title: str, start_msg: str, done_title: str, fn):
        self._set_buttons_state(False)
        self.append_log(start_title, start_msg)

        def task():
            result = fn()
            self.after(0, lambda: self._finish_worker(done_title, result))

        threading.Thread(target=task, daemon=True).start()

    def _finish_worker(self, done_title: str, result: str):
        self.append_log(done_title, result)
        self._set_buttons_state(True)

    def on_smart(self):
        d = self._selected_drive()
        if not d:
            return
        self._run_worker(
            f"SMART ({d}:)",
            "Consultando atributos e confiabilidade...",
            f"Resultado SMART ({d}:)",
            lambda: get_smart_info(d),
        )

    def on_chkdsk(self, repair: bool):
        d = self._selected_drive()
        if not d:
            return
        if repair:
            ok = messagebox.askyesno(
                "HD Doctor — Confirmar reparo",
                f"Executar 'chkdsk {d}: /f /r'?\nSe a unidade estiver em uso (ex.: C:), o Windows poderá agendar para a próxima reinicialização.",
            )
            if not ok:
                return
        modo = "Reparo (/f /r)" if repair else "Análise"
        self._run_worker(
            f"CHKDSK {modo} ({d}:)",
            "Executando em segundo plano... isso pode levar vários minutos.",
            f"Resultado CHKDSK ({d}:)",
            lambda: run_chkdsk(d, repair=repair),
        )


if __name__ == "__main__":
    app = HDDoctorApp()
    app.mainloop()