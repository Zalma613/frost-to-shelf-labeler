"""Egyszerű ablak a szerver mellé (macOS-en a csomagolt app így nem „ugrál” a Dockban):
státusz, a gépen és a hálózaton elérhető cím, a telefonos QR-kód és a leállítás."""
import threading
import webbrowser

import segno


def qr_matrix(text: str) -> list[list[int]]:
    return [list(row) for row in segno.make(text, error="m", micro=False).matrix]


def run_window(server, scheme: str, port: int, ips: list[str], on_quit=None) -> None:
    """A főszálon fut (a Tk ezt kéri); a szerver (uvicorn.Server) már háttérszálon megy."""
    import tkinter as tk

    root = tk.Tk()
    root.title("Frost to Shelf")
    root.resizable(False, False)
    bg, fg, accent = "#0b1a2e", "#e8f1fb", "#22d3ee"
    root.configure(bg=bg)

    local = f"{scheme}://localhost:{port}"
    phone = f"{scheme}://{ips[0]}:{port}" if ips else None

    tk.Label(root, text="Frost to Shelf", bg=bg, fg=fg, font=("Helvetica", 20, "bold")).pack(padx=28, pady=(22, 2))
    status = tk.Label(root, text="Indul…", bg=bg, fg="#fbbf24", font=("Helvetica", 13))
    status.pack()

    def link(text, url):
        lab = tk.Label(root, text=text, bg=bg, fg=accent, font=("Helvetica", 13, "underline"), cursor="pointinghand")
        lab.bind("<Button-1>", lambda _e: webbrowser.open(url))
        lab.pack(pady=(10, 0))

    tk.Label(root, text="Ezen a gépen:", bg=bg, fg=fg, font=("Helvetica", 11)).pack(pady=(14, 0))
    link(local, local)

    if phone:
        tk.Label(root, text="Telefonon / tableten (ugyanazon a wifin):", bg=bg, fg=fg,
                 font=("Helvetica", 11)).pack(pady=(14, 0))
        for ip in ips:
            link(f"{scheme}://{ip}:{port}", f"{scheme}://{ip}:{port}")
        m = qr_matrix(phone)
        n, border, cell = len(m), 3, 6
        size = (n + 2 * border) * cell
        cv = tk.Canvas(root, width=size, height=size, bg="white", highlightthickness=0)
        cv.pack(pady=(12, 0))
        for y, row in enumerate(m):
            for x, v in enumerate(row):
                if v:
                    cv.create_rectangle((x + border) * cell, (y + border) * cell,
                                        (x + border + 1) * cell, (y + border + 1) * cell, fill="black", width=0)
        if scheme == "https":
            tk.Label(root, text="Első megnyitáskor a böngésző figyelmeztet:\nSpeciális → Tovább (egyszeri).",
                     bg=bg, fg="#8aa0b8", font=("Helvetica", 10), justify="center").pack(pady=(8, 0))
    else:
        tk.Label(root, text="Nem találtam hálózati címet (nincs wifi?).", bg=bg, fg="#fbbf24",
                 font=("Helvetica", 11)).pack(pady=(14, 0))

    def quit_all():
        server.should_exit = True
        if on_quit:
            on_quit()
        root.destroy()

    tk.Button(root, text="Megnyitás böngészőben", command=lambda: webbrowser.open(local),
              highlightbackground=bg).pack(pady=(16, 4))
    tk.Button(root, text="Leállítás és kilépés", command=quit_all, highlightbackground=bg).pack(pady=(0, 20))
    root.protocol("WM_DELETE_WINDOW", quit_all)

    opened = [False]

    def poll():
        if getattr(server, "failed", None):
            status.config(text=f"Hiba: {server.failed}", fg="#f87171")
        elif server.started:
            status.config(text="● Fut", fg="#4ade80")
            if not opened[0]:
                opened[0] = True
                webbrowser.open(local)
        root.after(500, poll)

    poll()
    # macOS: a kattintás a Dock-ikonra hozza vissza az ablakot
    try:
        root.createcommand("tk::mac::ReopenApplication", lambda: (root.deiconify(), root.lift()))
    except tk.TclError:
        pass
    root.lift()
    root.attributes("-topmost", True)
    root.after(600, lambda: root.attributes("-topmost", False))
    root.mainloop()
