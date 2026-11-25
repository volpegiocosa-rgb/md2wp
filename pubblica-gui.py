#!/usr/bin/env python3
"""GUI GTK3 per pubblica-wp.py: incolli il Markdown, scegli le opzioni, crei la bozza WordPress.
Gira con il python di sistema (nessun venv da attivare)."""
import glob
import importlib.util
import os
import sys
import threading
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
# bs4 non è installato nel python di sistema: lo si prende (in coda al path) dal .venv del progetto.
sys.path += glob.glob(os.path.join(HERE, ".venv", "lib", "python3*", "site-packages"))

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402

spec = importlib.util.spec_from_file_location("pubwp", os.path.join(HERE, "pubblica-wp.py"))
pubwp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pubwp)
pubwp.load_env_file(os.path.join(HERE, ".env"))

FIELDS = [("autori", "Autori"), ("editore", "Editore"), ("giocatori", "Giocatori"),
          ("eta", "Età"), ("durata", "Durata"), ("costo", "Costo")]

DISCLAIMER = '<!-- wp:block {"ref":23329} /-->'  # pattern sincronizzato "Disclaimer Onesta"


class App(Gtk.Window):
    def __init__(self):
        super().__init__(title="Markdown → WordPress")
        self.set_default_size(900, 760)
        self.set_border_width(10)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add(box)

        grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        box.pack_start(grid, False, False, 0)
        self.title_e = self._entry(grid, 0, "Titolo articolo")
        self.game_e = self._entry(grid, 1, "Titolo gioco")
        self.field_e = {}
        for i, (key, label) in enumerate(FIELDS):
            self.field_e[key] = self._entry(grid, 2 + i, label)

        opts = Gtk.Box(spacing=16)
        box.pack_start(opts, False, False, 0)
        self.use_bgg = Gtk.CheckButton(label="Cerca su BoardGameGeek", active=True)
        self.use_price = Gtk.CheckButton(label="Cerca prezzo nei negozi", active=True)
        self.confirm = Gtk.CheckButton(label="Chiedi conferma prima di pubblicare", active=True)
        self.use_disclaimer = Gtk.CheckButton(label="Disclaimer onesta")
        for w in (self.use_bgg, self.use_price, self.confirm, self.use_disclaimer):
            opts.pack_start(w, False, False, 0)

        self.input_tv = self._textview(box, "Incolla qui il Markdown", editable=True)
        self.output_tv = self._textview(box, "Output Gutenberg", editable=False)

        bar = Gtk.Box(spacing=8)
        box.pack_start(bar, False, False, 0)
        self.btns = []
        for label, cb in (("Cerca dati gioco", self.on_search), ("Converti", self.on_convert),
                          ("Copia output", self.on_copy), ("Copia review", self.on_copy_review),
                          ("Salva output", self.on_save),
                          ("Crea bozza su WordPress", self.on_publish)):
            b = Gtk.Button(label=label)
            b.connect("clicked", cb)
            bar.pack_start(b, False, False, 0)
            self.btns.append(b)
        self.status = Gtk.Label(label="Pronto.", xalign=0)
        self.status.set_line_wrap(True)
        box.pack_start(self.status, False, False, 0)

    # --- helper UI ---
    def _entry(self, grid, row, label):
        grid.attach(Gtk.Label(label=label, xalign=1), 0, row, 1, 1)
        e = Gtk.Entry(hexpand=True)
        grid.attach(e, 1, row, 1, 1)
        return e

    def _textview(self, box, caption, editable):
        box.pack_start(Gtk.Label(label=caption, xalign=0), False, False, 0)
        sw = Gtk.ScrolledWindow(vexpand=True)
        tv = Gtk.TextView(editable=editable, wrap_mode=Gtk.WrapMode.WORD)
        sw.add(tv)
        box.pack_start(sw, True, True, 0)
        return tv

    @staticmethod
    def _text(tv):
        b = tv.get_buffer()
        return b.get_text(b.get_start_iter(), b.get_end_iter(), True)

    def set_status(self, msg):
        self.status.set_text(msg)

    def busy(self, on):
        for b in self.btns:
            b.set_sensitive(not on)

    def run_bg(self, work, done):
        """Esegue work() in un thread, poi done(result, errore) nel thread GUI."""
        self.busy(True)

        def target():
            try:
                res, err = work(), None
            except Exception as e:  # noqa: BLE001
                res, err = None, e
            GLib.idle_add(lambda: (self.busy(False), done(res, err)) and False)

        threading.Thread(target=target, daemon=True).start()

    def fields(self):
        return {k: e.get_text().strip() for k, e in self.field_e.items()}

    # --- azioni ---
    def on_search(self, _):
        query = self.game_e.get_text().strip()
        if not query:
            return self.set_status("Inserisci il titolo del gioco.")
        self.set_status("Ricerca in corso...")
        use_bgg, use_price = self.use_bgg.get_active(), self.use_price.get_active()

        def work():
            out = {"name": None, "game": None, "choices": [], "price": None}
            if use_bgg:
                results = pubwp.bgg_search_games(query)
                if len(results) == 1:
                    out["game"] = pubwp.bgg_get_game(results[0]["id"])
                else:
                    out["choices"] = results
            if use_price and not out["choices"]:
                name = (out["game"] or {}).get("name") or query
                out["price"] = pubwp.search_price(name)
            return out

        def done(res, err):
            if err:
                return self.set_status(f"Errore: {err}")
            if res["choices"]:
                return self.choose_game(res["choices"], use_price)
            self.apply_game(res)

        self.run_bg(work, done)

    def choose_game(self, results, use_price):
        dlg = Gtk.Dialog(title="Scegli il gioco", transient_for=self, modal=True)
        dlg.add_buttons("Annulla", Gtk.ResponseType.CANCEL, "OK", Gtk.ResponseType.OK)
        combo = Gtk.ComboBoxText()
        for r in results:
            combo.append_text(f"{r['name']} ({r['year']})" if r.get("year") else r["name"])
        combo.set_active(0)
        dlg.get_content_area().pack_start(combo, True, True, 10)
        dlg.show_all()
        resp, idx = dlg.run(), combo.get_active()
        dlg.destroy()
        if resp != Gtk.ResponseType.OK:
            return self.set_status("Ricerca annullata.")

        def work():
            game = pubwp.bgg_get_game(results[idx]["id"])
            price = pubwp.search_price(game.get("name") or "") if use_price else None
            return {"game": game, "price": price}

        self.set_status("Ricerca in corso...")
        self.run_bg(work, lambda res, err: self.set_status(f"Errore: {err}") if err else self.apply_game(res))

    def apply_game(self, res):
        g, p = res.get("game"), res.get("price")
        if g:
            for key, src in (("autori", "authors"), ("editore", "publisher"), ("giocatori", "players"),
                             ("eta", "age"), ("durata", "duration")):
                self.field_e[key].set_text(g.get(src, ""))
            if not self.title_e.get_text().strip():
                self.title_e.set_text(g.get("name", ""))
        if p and p["details"]:
            self.field_e["costo"].set_text(p["label"])
        self.set_status("Dati caricati. Controlla e correggi i campi se serve."
                        + ("" if not p or p["details"] else " Nessun prezzo trovato."))

    def convert(self):
        md = self._text(self.input_tv)
        if not md.strip():
            self.set_status("Incolla prima il Markdown.")
            return None
        out = pubwp.convert_document(md, pubwp.DEFAULT_TEMPLATE, self.fields())
        if self.use_disclaimer.get_active():
            i = out.find("<!-- wp:post-date")
            if i < 0:
                self.set_status("Blocco post-date non trovato: disclaimer non inserito.")
            else:
                out = out[:i] + DISCLAIMER + "\n\n" + out[i:]
        self.output_tv.get_buffer().set_text(out)
        return out

    def on_convert(self, _):
        if self.convert():
            self.set_status("Convertito.")

    def on_copy(self, _):
        text = self._text(self.output_tv)
        Gtk.Clipboard.get(Gdk_CLIPBOARD()).set_text(text, -1)
        self.set_status("Output copiato negli appunti.")

    def on_copy_review(self, _):
        """Attiva il disclaimer (resta nella pipeline: Converti, Salva, bozza), riconverte e copia."""
        self.use_disclaimer.set_active(True)
        if self.convert():
            Gtk.Clipboard.get(Gdk_CLIPBOARD()).set_text(self._text(self.output_tv), -1)
            self.set_status("Output con Disclaimer Onesta copiato negli appunti.")

    def on_save(self, _):
        text = self._text(self.output_tv)
        if not text.strip():
            return self.set_status("Niente da salvare: premi prima Converti.")
        dlg = Gtk.FileChooserDialog(title="Salva output", transient_for=self,
                                    action=Gtk.FileChooserAction.SAVE)
        dlg.add_buttons("Annulla", Gtk.ResponseType.CANCEL, "Salva", Gtk.ResponseType.OK)
        dlg.set_do_overwrite_confirmation(True)
        title = self.title_e.get_text().strip() or "articolo"
        dlg.set_current_name(f"{title}.wp.txt")
        path = dlg.get_filename() if dlg.run() == Gtk.ResponseType.OK else None
        dlg.destroy()
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            self.set_status(f"Salvato in {path}")

    def on_publish(self, _):
        title = self.title_e.get_text().strip() or self.game_e.get_text().strip()
        if not title:
            return self.set_status("Inserisci il titolo dell'articolo.")
        content = self.convert()
        if not content:
            return
        if self.confirm.get_active():
            dlg = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
                                    buttons=Gtk.ButtonsType.YES_NO,
                                    text=f"Pubblicare la bozza \"{title}\" su WordPress?")
            ok = dlg.run() == Gtk.ResponseType.YES
            dlg.destroy()
            if not ok:
                return self.set_status("Pubblicazione annullata.")
        self.set_status("Pubblicazione in corso...")

        def done(res, err):
            if err:
                return self.set_status(f"Errore: {err}")
            self.set_status(f"Bozza creata (id {res['id']}): {res['edit_url']}")
            webbrowser.open(res["edit_url"])

        self.run_bg(lambda: pubwp.wp_create_draft_post(title, content), done)


def Gdk_CLIPBOARD():
    from gi.repository import Gdk
    return Gdk.SELECTION_CLIPBOARD


if __name__ == "__main__":
    win = App()
    win.connect("destroy", Gtk.main_quit)
    win.show_all()
    Gtk.main()
