"""Janela principal do Abonário Latino (Qt Widgets, sem navegador embutido)."""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import quote, unquote

from PySide6.QtCore import (QAbstractListModel, QModelIndex, QObject, QPointF, QRectF, QRunnable, QSettings, Qt,
                            QThreadPool, QTimer, QUrl, Signal)
from PySide6.QtGui import (QAction, QActionGroup, QColor, QFont, QGuiApplication, QIcon, QImage, QKeySequence,
                           QPainter, QPainterPath, QPen, QTextCharFormat, QTextCursor, QTextDocument,
                           QTextImageFormat)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListView, QMainWindow, QMessageBox,
                               QPushButton, QSpinBox, QSplitter, QStyle, QTabBar, QTabWidget, QTextBrowser,
                               QTextEdit,
                               QToolBar, QToolButton, QMenu,
                               QVBoxLayout, QWidget)

from .. import __version__
from ..core.db import PERIODS, Database, Sentence
from ..core.lookup import Lookup, LookupResult
from ..core.textnorm import MAYBE, SURE, WORD_RE, lemma_key, normalize_token, tokenize
from . import render, themes

PAGE = 25
LAYOUTS = {"abaixo": "Abonações embaixo", "lado": "Abonações ao lado"}


def page_html(body: str) -> str:
    return f"<html><head><style>{render.CSS}</style></head><body>{body}</body></html>"


# ---------------------------------------------------------------------------
class HeadwordModel(QAbstractListModel):
    def __init__(self, heads: list[tuple[str, str]]) -> None:
        super().__init__()
        self.heads = heads

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.heads)

    def data(self, index, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and index.isValid():
            return self.heads[index.row()][1]
        return None


# -- palavras das definições: duplo clique abre a palavra numa aba nova ---------------
# seções do verbete que não são definições (títulos h2 que começam assim)
SECOES_SEM_PALAVRAS = ("Conjugação", "Declinação", "Formas encontradas")


def palavra_em(texto: str, i: int, known: Callable[[str], bool] | None = None) -> tuple[int, int, str] | None:
    """(início, fim, palavra) da palavra na posição i do texto; nada se não for palavra ou se
    `known` disser que não é forma latina conhecida (as definições são em português e inglês)."""
    for ini, fim, palavra in tokenize(texto):
        if ini <= i < fim:
            return None if known is not None and not known(palavra) else (ini, fim, palavra)
        if ini > i:
            break
    return None


# -- copiar a definição: um ícone por fonte e um, ao lado da palavra, para todas -------
FONTES = render.SOURCE_NAMES  # títulos h2 das fontes de definição
ICONE_COPIAR = "abonario:copiar"  # nome da imagem do ícone no documento do verbete


def copy_icon(cor: str, dpr: float = 1.0, size: int = 14) -> QImage:
    """Ícone de copiar (duas folhas sobrepostas) na cor dada, na densidade de pixels da tela."""
    img = QImage(round(size * dpr), round(size * dpr), QImage.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(dpr)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(cor), 1.2))
    front = QRectF(1.5, 4.5, 8, 8.5)
    back = front.translated(3, -3)
    covered = QPainterPath()
    covered.addRoundedRect(front.adjusted(-1, -1, 1, 1), 2, 2)
    whole = QPainterPath()
    whole.addRect(QRectF(0, 0, size, size))
    p.setClipPath(whole.subtracted(covered))  # a folha de trás só aparece onde a da frente não cobre
    p.drawRoundedRect(back, 1.5, 1.5)
    p.setClipping(False)
    p.drawRoundedRect(front, 1.5, 1.5)
    p.end()
    return img


def section_text(h2) -> str:
    """Texto simples da seção que começa no título h2 (até o próximo h1/h2), para copiar.

    Itens numerados levam o número; blocos recuados (exemplos), 3 espaços. Ficam fora as tabelas
    e o próprio ícone de copiar.
    """
    lines = []
    b = h2.next()
    while b.isValid() and b.blockFormat().headingLevel() not in (1, 2):
        if QTextCursor(b).currentTable() is None:
            text = b.text().replace("\ufffc", "").replace("\u2028", "\n").strip()
            if text:
                lst = b.textList()
                if lst is not None:
                    text = f"{lst.itemText(b) or '•'} {text}"
                elif b.blockFormat().indent() or b.blockFormat().leftMargin():
                    text = "   " + text.replace("\n", "\n   ")
                lines.append(text)
        b = b.next()
    return "\n".join(lines)


class Browser(QTextBrowser):
    link = Signal(str, str)  # tipo, valor
    link_new_tab = Signal(str, str)  # Ctrl+clique ou botão do meio: abrir numa aba nova
    word_new_tab = Signal(str)  # duplo clique numa palavra das definições: abrir numa aba nova

    def __init__(self) -> None:
        super().__init__()
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.anchorClicked.connect(self._clicked)
        self.document().setDocumentMargin(14)
        # palavras das definições: só o verbete liga (função que diz se a página tem uma palavra aberta)
        self.word_links: Callable[[], bool] | None = None
        # só abre palavras latinas conhecidas (as definições são em português e inglês)
        self.word_known: Callable[[str], bool] | None = None
        self._pending_word: str | None = None  # palavra do duplo clique, aberta ao soltar o botão
        self._link_time = 0.0  # quando um link foi clicado: o 2º clique já cai na página nova
        self._hover: tuple[int, int] | None = None  # palavra sublinhada sob o mouse
        self._hand = False  # a mãozinha foi posta por nós (e não pelo QTextBrowser, sobre um link)
        self._normal_cursor = self.viewport().cursor()
        # imagens gimg:<nome> das páginas da gramática (função que lê o banco)
        self.image_source: Callable[[str], bytes | None] | None = None

    def _clicked(self, url) -> None:
        self._link_time = time.monotonic()
        s = url.toString()
        if s.startswith("#"):  # nota de rodapé ou letra do índice, na mesma página
            self.scrollToAnchor(s[1:])
            return
        kind, _, value = s.partition(":")
        self.link.emit(kind, unquote(value))

    def setHtml(self, html: str) -> None:  # noqa: N802
        self._set_hover(None)  # o conteúdo muda: tira o sublinhado
        super().setHtml(html)

    def loadResource(self, rtype: int, url: QUrl):  # noqa: N802
        """Imagens gimg:<nome>?w=<largura> da gramática, reduzidas com suavização para a largura de
        exibição na densidade da tela (o Qt só as encolheria sem suavizar, serrilhando o texto)."""
        if url.scheme() == "gimg" and self.image_source is not None:
            data = self.image_source(quote(url.path(), safe="-_."))
            img = QImage.fromData(data) if data else QImage()
            if not img.isNull():
                query = dict(p.split("=", 1) for p in url.query().split("&") if "=" in p)
                if query.get("w", "").isdigit():
                    dpr = self.devicePixelRatioF()
                    target = round(int(query["w"]) * dpr)
                    if img.width() > target:
                        img = img.scaledToWidth(target, Qt.SmoothTransformation)
                    img.setDevicePixelRatio(dpr)
                return img
        return super().loadResource(rtype, url)

    # -- palavras das definições -------------------------------------------------------
    def _word_under(self, pos) -> tuple[int, int, str] | None:
        """Palavra das definições sob o ponto (área visível): (início, fim) no documento e a palavra."""
        if self.word_links is None or not self.word_links() or self.anchorAt(pos):
            return None
        doc = self.document()
        p = doc.documentLayout().hitTest(
            QPointF(pos.x() + self.horizontalScrollBar().value(), pos.y() + self.verticalScrollBar().value()),
            Qt.ExactHit)
        if p < 0:
            return None
        block = doc.findBlock(p)
        if block.blockFormat().headingLevel() or QTextCursor(block).currentTable() is not None:
            return None  # títulos e tabelas (conjugação)
        sec = block.previous()
        while sec.isValid() and sec.blockFormat().headingLevel() != 2:
            sec = sec.previous()
        if not sec.isValid() or sec.text().startswith(SECOES_SEM_PALAVRAS):
            return None  # avisos antes da 1ª seção, conjugação, formas encontradas
        found = palavra_em(block.text(), p - block.position(), self.word_known)
        if found is None:
            return None
        start, end, word = found
        return block.position() + start, block.position() + end, word

    def _set_hover(self, span: tuple[int, int] | None, over_link: bool = False) -> None:
        """Sublinha a palavra sob o mouse e põe a mãozinha (span=None desfaz)."""
        if span != self._hover:
            self._hover = span
            sels = []
            if span:
                cur = QTextCursor(self.document())
                cur.setPosition(span[0])
                cur.setPosition(span[1], QTextCursor.KeepAnchor)
                fmt = QTextCharFormat()
                fmt.setFontUnderline(True)
                sel = QTextEdit.ExtraSelection()
                sel.cursor = cur
                sel.format = fmt
                sels.append(sel)
            self.setExtraSelections(sels)
        if span and not self._hand:
            self._hand = True
            self.viewport().setCursor(Qt.PointingHandCursor)
        elif not span and self._hand:
            self._hand = False
            if not over_link:  # sobre um link, o QTextBrowser já cuida do cursor
                self.viewport().setCursor(self._normal_cursor)

    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        super().mouseMoveEvent(ev)
        pos = ev.position().toPoint()
        found = None if ev.buttons() else self._word_under(pos)
        self._set_hover(found[:2] if found else None, over_link=bool(self.anchorAt(pos)))

    def leaveEvent(self, ev) -> None:  # noqa: N802
        self._set_hover(None)
        super().leaveEvent(ev)

    def mouseDoubleClickEvent(self, ev) -> None:  # noqa: N802
        """Duplo clique numa palavra das definições: guarda a palavra (a aba abre ao soltar o botão)."""
        interval = QGuiApplication.styleHints().mouseDoubleClickInterval() / 1000
        if ev.button() == Qt.LeftButton and time.monotonic() - self._link_time > interval:
            found = self._word_under(ev.position().toPoint())
            if found:
                self._pending_word = found[2]
                ev.accept()
                return
        super().mouseDoubleClickEvent(ev)

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        """Fim do duplo clique numa palavra; ou botão do meio / Ctrl + botão esquerdo num link: aba nova."""
        word, self._pending_word = self._pending_word, None
        if word:
            super().mouseReleaseEvent(ev)  # a palavra não é link: o clique termina sem ativar nada
            QTimer.singleShot(0, lambda: self.word_new_tab.emit(word))
            return
        href = self.anchorAt(ev.position().toPoint())
        middle = ev.button() == Qt.MiddleButton
        ctrl_left = ev.button() == Qt.LeftButton and bool(ev.modifiers() & Qt.ControlModifier)
        if href and (middle or ctrl_left):
            self._link_time = time.monotonic()
            kind, _, value = href.partition(":")
            self.link_new_tab.emit(kind, unquote(value))
            ev.accept()
            return
        super().mouseReleaseEvent(ev)


class SearchBox(QLineEdit):
    """Campo de busca; Alt+Enter pede a pesquisa numa aba nova."""
    new_tab_requested = Signal()

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        if ev.key() in (Qt.Key_Return, Qt.Key_Enter) and ev.modifiers() & Qt.AltModifier:
            self.new_tab_requested.emit()
            ev.accept()
            return
        super().keyPressEvent(ev)


class HeadwordList(QListView):
    """Lista de verbetes; botão do meio, ou Ctrl + botão esquerdo, abre a palavra numa aba nova."""
    open_in_new_tab = Signal(QModelIndex)

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        idx = self.indexAt(ev.position().toPoint())
        middle = ev.button() == Qt.MiddleButton
        ctrl_left = ev.button() == Qt.LeftButton and bool(ev.modifiers() & Qt.ControlModifier)
        if idx.isValid() and (middle or ctrl_left):
            self.open_in_new_tab.emit(idx)
            ev.accept()
            return
        super().mouseReleaseEvent(ev)


class TabBar(QTabBar):
    """Barra de abas; o botão do meio sobre uma aba a fecha (como no navegador)."""
    middle_clicked = Signal(int)

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        if ev.button() == Qt.MiddleButton:
            i = self.tabAt(ev.position().toPoint())
            if i >= 0:
                self.middle_clicked.emit(i)
                ev.accept()
                return
        super().mouseReleaseEvent(ev)


@dataclass
class TabState:
    """O "caderninho" de cada aba: o que é guardado ao sair dela e reaberto ao voltar."""
    title: str = "Início"
    history: list = field(default_factory=list)   # o "voltar/avançar" desta aba
    hpos: int = -1
    res: LookupResult | None = None               # palavra pesquisada e sua análise
    key: str | None = None                        # chave do verbete aberto (amo)
    body: str = ""                              # páginas sem verbete (início, definições)
    scroll: int = 0                               # posição de leitura no verbete
    quotes: tuple | None = None                   # o que o painel de trechos mostrava
    quotes_tab: int = 0
    search_text: str = ""


# -- contagem em segundo plano ------------------------------------------------------------
class _CountSignals(QObject):
    done = Signal(int, object)  # (token, (total, {período: trechos}) ou None se falhou)


class _CountTask(QRunnable):
    def __init__(self, fn, token: int, signals: _CountSignals) -> None:
        super().__init__()
        self.fn, self.token, self.signals = fn, token, signals

    def run(self) -> None:
        try:
            res = self.fn()
        except Exception:  # noqa: BLE001
            res = None
        try:
            self.signals.done.emit(self.token, res)
        except RuntimeError:  # painel já fechado (programa encerrando)
            pass


def count_with_periods(db: Database, terms: list, op: str, accept,
                       period: str) -> tuple[int, dict[str, int]]:
    """(total com o filtro de período, {período: trechos}). Com `accept` (expressão exata, lemas
    próximos), conta conferindo cada trecho; num banco sem blocos de período, sem a divisão."""
    if accept is not None:
        pc: dict[str, int] = {}
        n = db.count_filtered(terms, accept, op, periods=pc)
        return (pc.get(period, 0) if period else n), pc
    pc = db.period_counts(terms, op)
    if pc:
        return (pc.get(period, 0) if period else sum(pc.values())), pc
    return db.count_sentences(terms, op, period=period), {}


class QuotesList(QWidget):
    """Lista paginada de trechos para um conjunto de termos."""
    counted = Signal()

    def __init__(self, db: Database, owner: "QuotesPanel") -> None:
        super().__init__()
        self.db, self.owner = db, owner
        self.view = Browser()
        self.view.link.connect(self._link)
        self.view.link_new_tab.connect(self._link)  # Ctrl+clique / botão do meio: como clique normal
        self.more = QPushButton("Carregar mais trechos")
        self.more.clicked.connect(self.load_more)
        self.info = QLabel()
        self.info.setTextFormat(Qt.RichText)
        self.info.linkActivated.connect(lambda code: self.owner.set_period(code))  # clique num período
        self.pcounts: dict[str, int] = {}  # trechos por período ("" = sem período)
        self.kwic_btn = QToolButton()
        self.kwic_btn.setText("Concordância")
        self.kwic_btn.setCheckable(True)
        self.kwic_btn.setToolTip("Uma linha por ocorrência, com a palavra no centro (clique de novo para a lista)")
        self.kwic_btn.toggled.connect(lambda on: self.owner.set_kwic(on))
        bar = QHBoxLayout()
        bar.addWidget(self.info, 1)
        bar.addWidget(self.kwic_btn)
        bar.addWidget(self.more)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.view, 1)
        lay.addLayout(bar)
        self.terms: list[str] = []
        self.termset: set[str] = set()
        self.parts: list[str] = []
        self.sents: dict[int, Sentence] = {}
        self.last_rk = 0
        self.total: int | None = None
        self.token = 0
        self.signals = _CountSignals()
        self.signals.done.connect(self._count_done)
        self.empty_msg = ""
        self._has_more = False
        self.phrase: list[str] | None = None
        self.by_lemma = False
        self.foreign: dict[str, set[str]] = {}
        self.skips: dict[int, set[str]] = {}
        self.near: tuple[set[str], set[str], int] | None = None  # lemas próximos: (formas A, formas B, distância)

    def _filter(self):
        """(op, accept) da busca: a expressão exata e os lemas próximos pedem todos os termos e
        conferem cada trecho; senão, qualquer termo, sem conferência."""
        if self.phrase:
            words = self.phrase
            return "AND", lambda t: render.contains_phrase(t, words, self.db.terms_for)
        if self.near:
            set_a, set_b, dist = self.near
            return "AND", lambda t: render.near_ok(t, set_a, set_b, self.db.terms_for, dist)
        return "OR", None

    def set_terms(self, terms: list, empty_msg: str = "", phrase: list[str] | None = None,
                  hl: list[str] | None = None, foreign: dict[str, set[str]] | None = None,
                  near: tuple[set[str], int] | None = None) -> None:
        """terms: termos do índice (busca por qualquer um); phrase: palavras de uma expressão (em
        sequência); hl: formas a destacar, quando os termos são marcas de lema (0amo, 1amo);
        foreign: formas de hl que também são de outros lemas (em edo, est -> {sum});
        near: (formas de outro lema, distância): só os trechos com as duas palavras perto (os termos
        são então dois grupos, um de cada lema)."""
        self.token += 1
        self.phrase = phrase if phrase and len(phrase) > 1 else None
        self.terms = list(self.phrase) if self.phrase else [t for t in dict.fromkeys(terms) if t]
        self.by_lemma = hl is not None and not self.phrase
        self.near = (set(hl), set(near[0]), near[1]) if near and self.by_lemma else None
        self.termset = set(hl) if self.by_lemma else set(self.terms)
        if self.near:
            self.termset |= self.near[1]
        self.foreign = (foreign or {}) if self.by_lemma else {}
        self.parts, self.sents, self.skips, self.last_rk, self.total = [], {}, {}, 0, None
        self.pcounts = {}
        self.empty_msg = empty_msg
        if self.terms:
            db, terms_ = self.db, list(dict.fromkeys(self.terms))
            op, accept = self._filter()
            period = self.owner.filters()[0]
            QThreadPool.globalInstance().start(_CountTask(
                lambda: count_with_periods(db, terms_, op, accept, period), self.token, self.signals))
        self.load_more(reset=True)

    def _count_done(self, token: int, res) -> None:
        if token == self.token:
            self.total, self.pcounts = res if res else (None, {})
            self._update_info()
            self.counted.emit()

    def _update_info(self) -> None:
        shown = len(self.sents)
        tot = "…" if self.total is None else render.fmt_n(self.total)
        text = f"{render.fmt_n(shown)} de {tot} trechos" if self.terms else ""
        if self.terms and self.pcounts:  # contagem por período: clique para filtrar
            cur = self.owner.filters()[0]
            parts = []
            for code in (*PERIODS, ""):
                n = self.pcounts.get(code)
                if not n:
                    continue
                label = f"{PERIODS.get(code, 'sem período')} {render.fmt_n(n)}"
                if code == cur and cur:
                    parts.append(f"<b>{label}</b>")
                elif not code:  # sem período: não há filtro para ele
                    parts.append(label)
                else:
                    parts.append(f'<a href="{code}">{label}</a>')
            if cur:
                parts.append('<a href="*">todos</a>')
            text += " · " + " · ".join(parts)
        self.info.setText(text)
        self.more.setEnabled(bool(self.terms) and (self.total is None or shown < self.total) and self._has_more)

    def load_more(self, reset: bool = False) -> None:
        period, author = self.owner.filters()
        words = self.phrase
        # expressão: todas as palavras, conferindo a sequência; lemas próximos: os dois, conferindo a
        # distância
        op, accept = self._filter()
        if accept is None and not self.owner.proper_query():  # pula trechos só com nome próprio
            none_ok = self.by_lemma  # pela marca de lema: aceita o trecho sem forma reconhecida (secum)
            accept = lambda t: render.has_common_match(t, self.termset, self.db.terms_for, none_ok)  # noqa: E731
        try:
            terms = list(dict.fromkeys(self.terms))
            new, self.last_rk = self.db.sentences(terms, self.last_rk, PAGE, period, author, accept, op)
        except Exception:  # noqa: BLE001  nunca deixa na tela os trechos da busca anterior
            new = []
        self._has_more = len(new) == PAGE
        for s in new:
            self.sents[s.id] = s
            skip = self.skips[s.id] = self._skip(s) if self.foreign else set()
            self.parts.append(render.quote_html(s, self.termset, self.db.terms_for, words, skip))
        self.rerender(keep_scroll=not reset)
        self._update_info()

    def _skip(self, s: Sentence) -> set[str]:
        """Formas do destaque que neste trecho são, provavelmente, de outro lema: o trecho tem também
        a marca dele no índice (em edo, o est de um trecho que tem sum)."""
        found: dict[str, set[str]] = {}  # lema de fora -> formas dele no trecho
        for m in WORD_RE.finditer(s.text):
            for f in self.termset.intersection(self.db.terms_for(m.group())):
                for o in self.foreign.get(f, ()):
                    found.setdefault(o, set()).add(f)
        skip: set[str] = set()
        for o, fs in found.items():
            if self.db.sentence_has(s.rk, [SURE + o, MAYBE + o]):
                skip |= fs
        return skip

    def rerender(self, keep_scroll: bool = True) -> None:
        """Redesenha os trechos já carregados (usado também ao trocar de tema)."""
        bar = self.view.verticalScrollBar()
        pos = bar.value() if keep_scroll else 0
        if not self.parts:
            if not self.db.has_corpus:
                msg = "Os textos das abonações ainda não foram incluídos nesta versão."
            else:
                msg = self.empty_msg or "Nenhum trecho encontrado nos textos."
            self.view.setHtml(page_html(f'<p class="muted">{render.e(msg)}</p>'))
        elif getattr(self.owner, "kwic", False):  # concordância: uma linha por ocorrência
            items = [(s, render.hit_spans(s.text, self.termset, self.db.terms_for, self.phrase,
                                          self.skips.get(s.id, set()))) for s in self.sents.values()]
            self.view.setHtml(page_html(render.kwic_html(items)))
        else:
            self.view.setHtml(page_html("".join(self.parts)))
        bar.setValue(pos)

    def _link(self, kind: str, value: str) -> None:
        if not value.isdigit():
            return
        s = self.sents.get(int(value))
        if kind == "cp" and s:
            QGuiApplication.clipboard().setText(f"{s.text}\n— {s.citation()}")
            self.owner.window().statusBar().showMessage("Trecho copiado com a referência.", 4000)
        elif kind == "ctx" and s:
            ContextDialog(self.db, s, self.termset, self, self.phrase,
                          self.skips.get(s.id, set()), set(self.foreign)).exec()
        elif kind == "voc" and s:
            self.owner.open_link.emit("v", str(s.work.id))


class ContextDialog(QDialog):
    def __init__(self, db: Database, s: Sentence, termset: set[str], parent=None,
                 phrase: list[str] | None = None, skip: set[str] | frozenset = frozenset(),
                 others: set[str] | frozenset = frozenset(), note: str = "") -> None:
        """skip: formas a não destacar no trecho (são de outro lema); others: formas que também são de
        outro lema, que nos trechos vizinhos ficam sem destaque (não se sabe de qual lema são);
        note: aviso acima do texto."""
        super().__init__(parent)
        self.setWindowTitle("Contexto")
        self.resize(720, 460)
        view = QTextBrowser()
        parts = [f'<p class="muted"><i>{render.e(note)}</i></p>'] if note else []
        for sid, text in db.context(s.id, 4):
            if phrase:
                body = render.highlight_phrase(text, phrase, db.terms_for)
            elif sid == s.id:
                body = render.highlight(text, termset, db.terms_for, skip)
            else:
                body = render.highlight(text, termset, db.terms_for, others)
            parts.append(f"<p><b>{body}</b></p>" if sid == s.id else f'<p class="muted">{body}</p>')
        parts.append(f'<p class="qcit">— {render.e(s.citation())}</p>')
        view.setHtml(page_html("".join(parts)))
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText("Fechar")  # o Qt não traz a tradução
        copy = buttons.addButton("Copiar trecho", QDialogButtonBox.ActionRole)
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(f"{s.text}\n— {s.citation()}"))
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(view)
        lay.addWidget(buttons)


class QuotesPanel(QWidget):
    open_link = Signal(str, str)  # pede à janela uma página (vocabulário da obra: "v", id)

    def __init__(self, db: Database) -> None:
        super().__init__()
        self.db = db
        self.title = QLabel("Abonações")
        f = self.title.font()
        f.setBold(True)
        self.title.setFont(f)
        self.period = QComboBox()
        self.period.addItem("Todos os períodos", "")
        for code, name in PERIODS.items():
            self.period.addItem(f"Só latim {name}", code)
        self.author = QLineEdit()
        self.author.setPlaceholderText("filtrar por autor")
        self.author.setClearButtonEnabled(True)
        self.author.setMaximumWidth(220)
        self.no_amb = QCheckBox("excluir formas ambíguas")
        self.no_amb.setToolTip("Na aba de todas as formas, mostra só os trechos em que a palavra é deste lema "
                               "com certeza: pelo contexto (textos lematizados) ou por ser forma só dele")
        self.header = QGridLayout()
        self.header.setContentsMargins(0, 0, 0, 0)
        self._compact: bool | None = None
        self.set_compact(False)
        self.tabs = QTabWidget()
        self.exact = QuotesList(db, self)
        self.all = QuotesList(db, self)
        self.tabs.addTab(self.exact, "Esta forma")
        self.tabs.addTab(self.all, "Todas as formas")
        # dois lemas próximos (na aba de todas as formas): outra palavra e a distância máxima
        self.near_word = QLineEdit()
        self.near_word.setPlaceholderText("outra palavra")
        self.near_word.setClearButtonEnabled(True)
        self.near_word.setMaximumWidth(180)
        self.near_word.setToolTip("Mostra só os trechos em que as duas palavras (qualquer forma de cada uma) "
                                  "aparecem perto uma da outra")
        self.near_dist = QSpinBox()
        self.near_dist.setRange(1, 20)
        self.near_dist.setValue(5)
        self._near_key: tuple[str, int] = ("", 0)
        nb = QHBoxLayout()
        nb.addWidget(QLabel("Só os trechos com"))
        nb.addWidget(self.near_word)
        nb.addWidget(QLabel("a até"))
        nb.addWidget(self.near_dist)
        nb.addWidget(QLabel("palavras de distância"))
        nb.addStretch(1)
        self.all.layout().insertLayout(0, nb)
        self.near_word.editingFinished.connect(self._near_changed)
        self.near_word.textChanged.connect(lambda t: t.strip() or self._near_changed())  # limpou o campo
        self.near_dist.valueChanged.connect(self._near_changed)
        self.exact.counted.connect(self._labels)
        self.all.counted.connect(self._labels)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.addLayout(self.header)
        lay.addWidget(self.tabs, 1)
        self.period.currentIndexChanged.connect(self.reload)
        self.author.editingFinished.connect(self.reload)
        self.no_amb.toggled.connect(self.reload)
        self.form = ""
        self.lemma = ""
        self.query = ""
        self.forms: list[str] = []

    TITLE = "Abonações — trechos de autores latinos de todos os períodos"

    def set_compact(self, compact: bool) -> None:
        """Cabeçalho numa linha (abonações embaixo) ou em duas (abonações ao lado, coluna estreita)."""
        if compact == self._compact:
            return
        self._compact = compact
        h = self.header
        for w in (self.title, self.no_amb, self.period, self.author):
            h.removeWidget(w)
        for col in range(4):
            h.setColumnStretch(col, 0)
        if compact:
            h.addWidget(self.title, 0, 0, 1, 4)
            h.addWidget(self.no_amb, 1, 0)
            h.addWidget(self.period, 1, 1)
            h.addWidget(self.author, 1, 2)
            h.setColumnStretch(3, 1)
            self.title.setText("Abonações")
        else:
            h.addWidget(self.title, 0, 0)
            h.addWidget(self.no_amb, 0, 1)
            h.addWidget(self.period, 0, 2)
            h.addWidget(self.author, 0, 3)
            h.setColumnStretch(0, 1)
            self.title.setText(self.TITLE)

    def filters(self) -> tuple[str, str]:
        return self.period.currentData() or "", self.author.text().strip()

    def set_period(self, code: str) -> None:
        """Escolhe o filtro de período (clique na contagem por período; "*" = todos)."""
        i = self.period.findData("" if code == "*" else code)
        if i >= 0:
            self.period.setCurrentIndex(i)

    kwic = False  # concordância ligada (vale para as duas abas)

    def set_kwic(self, on: bool) -> None:
        self.kwic = on
        for lst in (self.exact, self.all):
            lst.kwic_btn.blockSignals(True)
            lst.kwic_btn.setChecked(on)
            lst.kwic_btn.blockSignals(False)
            lst.rerender(keep_scroll=False)

    def proper_query(self) -> bool:
        """O usuário pesquisou um nome próprio (Roma, Caesar)? Então não filtra maiúsculas."""
        return bool(self.lemma[:1].isupper() or self.query[:1].isupper())

    def set_queries(self, form: str, lemma: str | None, forms: list[str], query: str = "") -> None:
        lemma = lemma or ""
        if lemma != self.lemma and self.near_word.text():  # outro lema: o "perto de" recomeça vazio
            self.near_word.blockSignals(True)
            self.near_word.clear()
            self.near_word.blockSignals(False)
            self._near_key = ("", 0)
        self.form, self.lemma, self.forms, self.query = form, lemma, forms, query
        self.reload()
        multi = len(WORD_RE.findall(lemma)) > 1  # expressão: não há "outras formas"
        self.tabs.setCurrentIndex(0 if (not lemma or multi or normalize_token(form) != normalize_token(lemma)) else 1)

    def _set_exact(self, form: str) -> None:
        words = [normalize_token(w) for w in WORD_RE.findall(form)] if form else []
        if len(words) > 1:
            self.exact.set_terms([], "A expressão não aparece, nessa sequência, nos textos.", phrase=words)
        else:
            self.exact.set_terms(words)

    def show_form(self, form: str) -> None:
        self.form = form
        self._set_exact(form)
        self._labels()
        self.tabs.setCurrentIndex(0)

    def _near_changed(self) -> None:
        """Refaz a busca de todas as formas só se a outra palavra ou a distância mudaram."""
        word = self.near_word.text().strip()
        key = (word, self.near_dist.value() if word else 0)
        if key != self._near_key:
            self._near_key = key
            self.reload()

    def _near_lemma(self, word: str) -> tuple[str, list[str], list[str]]:
        """Da outra palavra (dois lemas próximos): (lema, termos do índice, formas a destacar). O lema
        é a leitura mais importante da forma (patriae -> patria); palavra desconhecida vale como forma."""
        w = normalize_token(word)
        rows = self.db.lemmas_of(w)
        if not rows:
            return word, [w], [w]
        lk = lemma_key(rows[0].key)
        terms = [SURE + lk] if self.no_amb.isChecked() else [SURE + lk, MAYBE + lk]
        forms = [f for lid in self.db.lemmas_for_key(rows[0].key) for f, *_ in self.db.forms_of(lid)]
        return rows[0].lemma, terms, list(dict.fromkeys(forms + self.db.derived_forms(lk)))

    near_label = ""  # lema da outra palavra, quando a busca é de dois lemas próximos

    def reload(self) -> None:
        self._set_exact(self.form)
        multi = len(WORD_RE.findall(self.lemma)) > 1
        # todas as formas: pelas marcas de lema do índice (0lema certo, 1lema possível), e não pela
        # lista de formas; assim o "est" de sum não entra em edo. Destaque: formas do verbete, das
        # palavras derivadas (amātus de amō) e das equivalentes (ā de ab), menos, em cada trecho, as que
        # também são de outro lema cuja marca o trecho tem (o est de sum, num trecho de edo)
        lk = "" if multi else lemma_key(self.lemma)
        word = self.near_word.text().strip()
        self.near_label = ""
        if lk:
            terms = [SURE + lk] if self.no_amb.isChecked() else [SURE + lk, MAYBE + lk]
            hl = list(dict.fromkeys(self.forms + self.db.derived_forms(lk)))
            foreign = self.db.foreign_lemmas(lk, hl)
            if word:  # dois lemas próximos: um grupo de termos de cada lema, todos os grupos no trecho
                self.near_label, t2, forms2 = self._near_lemma(word)
                self.all.set_terms([tuple(terms), tuple(t2)], "Sem trechos com as duas palavras perto.",
                                   hl=hl, foreign=foreign, near=(forms2, self.near_dist.value()))
            else:
                self.all.set_terms(terms, "Sem trechos para este lema.", hl=hl, foreign=foreign)
        else:
            self.all.set_terms([], "Sem trechos para este lema.")
        self.tabs.setTabEnabled(1, bool(self.lemma) and not multi)
        self._labels()

    def _labels(self) -> None:
        def n(lst: QuotesList) -> str:
            return "" if lst.total is None else f" ({render.fmt_n(lst.total)})"
        multi = len(WORD_RE.findall(self.form)) > 1
        label0 = "Esta expressão" if multi else "Esta forma"
        self.tabs.setTabText(0, f"{label0}: {self.form}{n(self.exact)}" if self.form else label0)
        if self.lemma and len(WORD_RE.findall(self.lemma)) > 1:
            self.tabs.setTabText(1, "Todas as formas")
        else:
            near = f" perto de {self.near_label}" if self.near_label else ""
            self.tabs.setTabText(1, f"Todas as formas de {self.lemma}{near}{n(self.all)}" if self.lemma
                                 else "Todas as formas")
        self.title.setText("Abonações" if self._compact else self.TITLE)

    def zoom(self, step: int) -> None:
        for b in (self.exact.view, self.all.view):
            b.zoomIn(step) if step > 0 else b.zoomOut(-step)

    def restyle(self, muted: str) -> None:
        for lst in (self.exact, self.all):
            lst.info.setStyleSheet(f"color:{muted}")
            lst.rerender()


# ---------------------------------------------------------------------------
class MainWindow(QMainWindow):
    def __init__(self, db: Database) -> None:
        super().__init__()
        self.db = db
        self.lookup = Lookup(db)
        self._cur_res: LookupResult | None = None
        self._cur_key: str | None = None
        self.settings = QSettings("AbonarioLatino", "AbonarioLatino")
        self.history: list[tuple[str, str]] = []
        self.hpos = -1
        self.zoom_level = 0
        self.setWindowTitle("Abonário Latino — dicionário latino com abonações")
        self.resize(1280, 860)

        # barra de ferramentas
        tb = QToolBar("Navegação")
        tb.setMovable(False)
        self.addToolBar(tb)
        st = self.style()
        self.act_back = QAction(st.standardIcon(QStyle.SP_ArrowBack), "Voltar", self)
        self.act_back.setShortcut(QKeySequence.Back)
        self.act_back.triggered.connect(lambda: self.go_history(-1))
        self.act_fwd = QAction(st.standardIcon(QStyle.SP_ArrowForward), "Avançar", self)
        self.act_fwd.setShortcut(QKeySequence.Forward)
        self.act_fwd.triggered.connect(lambda: self.go_history(1))
        tb.addAction(self.act_back)
        tb.addAction(self.act_fwd)
        self.search = SearchBox()
        self.search.new_tab_requested.connect(lambda: self.do_search(new_tab=True))
        self.search.setPlaceholderText("Pesquise uma palavra ou forma flexionada — ex.: amavissemus, cepit, virumque, michi, *tio")
        self.search.setClearButtonEnabled(True)
        f = self.search.font()
        f.setPointSize(f.pointSize() + 2)
        self.search.setFont(f)
        self.search.returnPressed.connect(self.do_search)
        self.search.textEdited.connect(self.scroll_list)
        self.mode = QComboBox()
        self.mode.addItem("Palavra ou forma", "word")
        self.mode.addItem("Nas definições", "defs")
        if db.has_grammar:
            self.mode.addItem("Na gramática", "gram")
        go = QPushButton("Pesquisar")
        go.clicked.connect(self.do_search)
        tb.addWidget(self.search)
        tb.addWidget(self.mode)
        tb.addWidget(go)
        find = QAction("Pesquisar", self)
        find.setShortcut(QKeySequence.Find)
        find.triggered.connect(lambda: (self.search.setFocus(), self.search.selectAll()))
        self.addAction(find)
        # atalhos das abas: Ctrl+T nova, Ctrl+W fecha, Ctrl+Tab / Ctrl+Shift+Tab alternam
        for text, keys, slot in (
            ("Nova aba", QKeySequence.AddTab, lambda: self.new_tab()),
            ("Fechar aba", QKeySequence.Close, lambda: self.close_tab(self.tabbar.currentIndex())),
            ("Próxima aba", QKeySequence.NextChild, lambda: self._cycle_tab(1)),
            ("Aba anterior", QKeySequence.PreviousChild, lambda: self._cycle_tab(-1)),
        ):
            act = QAction(text, self)
            act.setShortcuts(keys)
            act.triggered.connect(slot)
            self.addAction(act)
        tb.addSeparator()
        a_minus = QAction("A−", self)
        a_minus.setShortcut(QKeySequence.ZoomOut)
        a_minus.triggered.connect(lambda: self.zoom(-1))
        a_plus = QAction("A+", self)
        a_plus.setShortcut(QKeySequence.ZoomIn)
        a_plus.triggered.connect(lambda: self.zoom(1))
        tb.addAction(a_minus)
        tb.addAction(a_plus)
        # tema: claro, sépia ou escuro
        self.theme_btn = QToolButton()
        self.theme_btn.setText("Tema")
        self.theme_btn.setToolTip("Aparência: claro, sépia ou escuro")
        self.theme_btn.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self)
        group = QActionGroup(self)
        group.setExclusive(True)
        self.theme_actions: dict[str, QAction] = {}
        for key, t in themes.THEMES.items():
            act = QAction(t["label"], self, checkable=True)
            act.triggered.connect(lambda _checked=False, k=key: self.apply_theme(k))
            group.addAction(act)
            menu.addAction(act)
            self.theme_actions[key] = act
        self.theme_btn.setMenu(menu)
        tb.addWidget(self.theme_btn)
        # disposição: abonações embaixo do verbete ou ao lado (escolha de cada usuário)
        self.layout_btn = QToolButton()
        self.layout_btn.setText("Disposição")
        self.layout_btn.setToolTip("Abonações embaixo do verbete ou ao lado dele")
        self.layout_btn.setPopupMode(QToolButton.InstantPopup)
        lmenu = QMenu(self)
        lgroup = QActionGroup(self)
        lgroup.setExclusive(True)
        self.layout_actions: dict[str, QAction] = {}
        for key, label in LAYOUTS.items():
            act = QAction(label, self, checkable=True)
            act.triggered.connect(lambda _checked=False, k=key: self.set_layout(k))
            lgroup.addAction(act)
            lmenu.addAction(act)
            self.layout_actions[key] = act
        self.layout_btn.setMenu(lmenu)
        tb.addWidget(self.layout_btn)
        if db.has_grammar:
            a_grammar = QAction("Gramática", self)
            a_grammar.setToolTip("Gramática de Allen & Greenough: sumário (Ctrl+clique abre numa aba nova)")
            a_grammar.triggered.connect(self._grammar_button)
            tb.addAction(a_grammar)
        a_about = QAction("Fontes e licenças", self)
        a_about.triggered.connect(self.about)
        tb.addAction(a_about)

        # lista de verbetes
        self.model = HeadwordModel(db.headwords())
        self.list = HeadwordList()
        self.list.open_in_new_tab.connect(lambda idx: self.list_open(idx, new_tab=True))
        self.list.setModel(self.model)
        self.list.setUniformItemSizes(True)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.activated.connect(self.list_open)
        self.list.clicked.connect(self.list_open)
        self.list.setMinimumWidth(190)

        self.entry = Browser()
        self.entry.image_source = db.grammar_image
        self.entry.link.connect(self.on_link)
        self.entry.link_new_tab.connect(self.on_link_new_tab)
        # duplo clique numa palavra das definições (com uma palavra aberta): abre numa aba nova
        self.entry.word_links = lambda: self._cur_res is not None
        self.entry.word_known = lambda w: self.db.known_form(normalize_token(w))
        self.entry.word_new_tab.connect(lambda w: self.on_link_new_tab("w", w))
        self.quotes = QuotesPanel(db)
        self.quotes.open_link.connect(self.on_link)
        right = QSplitter(Qt.Vertical)  # orientação trocada por set_layout()
        right.addWidget(self.entry)
        right.addWidget(self.quotes)
        right.setStretchFactor(0, 3)
        right.setStretchFactor(1, 2)
        right.setChildrenCollapsible(False)
        self.split = right
        self.layout_mode: str | None = None
        self._split_states: dict[str, object] = {}
        # abas: cada uma guarda uma palavra (verbete, trechos e "voltar/avançar" próprios)
        self.tabbar = TabBar()
        self.tabbar.setTabsClosable(True)
        self.tabbar.setMovable(True)
        self.tabbar.setDocumentMode(True)
        self.tabbar.setExpanding(False)
        self.tabbar.setElideMode(Qt.ElideRight)
        self.tabbar.currentChanged.connect(self._tab_changed)
        self.tabbar.tabCloseRequested.connect(self.close_tab)
        self.tabbar.middle_clicked.connect(self.close_tab)
        self.tabbar.tabMoved.connect(self._tab_moved)
        new_btn = QToolButton()
        new_btn.setText("+")
        new_btn.setToolTip("Nova aba (Ctrl+T)")
        new_btn.setAutoRaise(True)
        new_btn.clicked.connect(lambda: self.new_tab())
        tabrow = QHBoxLayout()
        tabrow.setContentsMargins(0, 0, 0, 0)
        tabrow.setSpacing(2)
        tabrow.addWidget(self.tabbar)
        tabrow.addWidget(new_btn)
        tabrow.addStretch(1)
        content = QWidget()
        clay = QVBoxLayout(content)
        clay.setContentsMargins(0, 0, 0, 0)
        clay.setSpacing(0)
        clay.addLayout(tabrow)
        clay.addWidget(right, 1)
        self.tab_states: list[TabState] = []
        self._cur_tab: TabState | None = None
        self._tab_loading = False
        main = QSplitter(Qt.Horizontal)
        main.addWidget(self.list)
        main.addWidget(content)
        main.setStretchFactor(1, 1)
        main.setSizes([230, 1050])
        self.hsplit = main
        self.setCentralWidget(main)
        self.statusBar().showMessage(f"Base local: {self._stats_text()}")
        self._restore()
        self._entry_body = ""
        self._muted = themes.THEMES["claro"]["css"]["muted"]  # cor do ícone de copiar (segue o tema)
        self._native_style = QApplication.instance().style().name()
        self.set_entry(self.welcome())
        first = TabState(body=self._entry_body)
        self.tab_states.append(first)
        self._cur_tab = first
        self._tab_loading = True
        self.tabbar.addTab("Início")
        self._tab_loading = False
        self.apply_theme(str(self.settings.value("theme", "claro")), save=False)
        self._nav_buttons()

    # -- tema e conteúdo ---------------------------------------------------------------
    def set_entry(self, body: str) -> None:
        self._entry_body = body
        self.entry.setHtml(page_html(body))
        self._add_copy_icons()

    # -- copiar a definição ------------------------------------------------------------
    def _copy_sections(self) -> list[tuple[int, str, str]]:
        """Fontes do verbete exibido que têm definição: (nº do bloco do título, título, texto)."""
        if self._cur_res is None:
            return []
        out = []
        b = self.entry.document().begin()
        while b.isValid():
            if b.blockFormat().headingLevel() == 2:
                title = b.text().replace(chr(0xFFFC), "").strip()
                if title.startswith(FONTES):
                    text = section_text(b)
                    if text:
                        out.append((b.blockNumber(), title, text))
            b = b.next()
        return out

    def _add_copy_icons(self) -> None:
        """Ícone de copiar no título de cada fonte com definição e, se houver alguma, ao lado da palavra (h1)."""
        sections = self._copy_sections()
        if not sections:
            return
        doc = self.entry.document()
        doc.addResource(QTextDocument.ImageResource, QUrl(ICONE_COPIAR),
                        copy_icon(self._muted, self.entry.devicePixelRatioF()))
        for number, title, _ in sections:
            self._insert_copy_icon(doc.findBlockByNumber(number), f"copy:{number}",
                                   f"Copiar a definição ({title.split(' (')[0]})")
        h1 = self._h1()
        if h1.isValid():
            self._insert_copy_icon(h1, "copy:todas", "Copiar as definições de todas as fontes")

    def _h1(self):
        """Bloco do título da palavra (h1) no verbete exibido; inválido se não houver."""
        b = self.entry.document().begin()
        while b.isValid() and b.blockFormat().headingLevel() != 1:
            b = b.next()
        return b

    @staticmethod
    def _insert_copy_icon(block, href: str, tip: str) -> None:
        cur = QTextCursor(block)
        cur.movePosition(QTextCursor.EndOfBlock)
        space = cur.charFormat()
        space.setToolTip(tip)  # a dica aparece também com o mouse na metade esquerda do ícone
        cur.insertText("  ", space)
        fmt = QTextImageFormat()
        fmt.setName(ICONE_COPIAR)
        fmt.setWidth(14)
        fmt.setHeight(14)
        fmt.setVerticalAlignment(QTextCharFormat.AlignMiddle)
        fmt.setAnchor(True)
        fmt.setAnchorHref(href)
        fmt.setToolTip(tip)
        cur.insertImage(fmt)

    def copy_definition(self, which: str) -> None:
        """Copia a palavra e a definição de uma fonte (nº do bloco do título) ou de todas ("todas").

        O nome das fontes não entra no texto; definições de fontes diferentes ficam separadas por uma linha
        em branco.
        """
        sections = self._copy_sections()
        if which != "todas":
            sections = [s for s in sections if str(s[0]) == which]
        if not sections:
            return
        text = "\n\n".join(body for _, _, body in sections)
        h1 = self._h1()
        word = h1.text().replace(chr(0xFFFC), "").strip() if h1.isValid() else ""
        if word:
            text = f"{word}\n{text}"
        QGuiApplication.clipboard().setText(text)
        names = ", ".join(title.split(" (")[0] for _, title, _ in sections)
        what = "Definições copiadas" if which == "todas" else "Definição copiada"
        self.statusBar().showMessage(f"{what} ({names}).", 4000)

    def apply_theme(self, name: str, save: bool = True) -> None:
        if name not in themes.THEMES:
            name = "claro"
        t = themes.THEMES[name]
        app = QApplication.instance()
        app.setStyle(t["style"] or self._native_style)
        app.setPalette(themes.palette(t) if t["palette"] else app.style().standardPalette())
        render.CSS = themes.css(t)
        self._muted = t["css"]["muted"]
        bar = self.entry.verticalScrollBar()
        pos = bar.value()
        self.set_entry(self._entry_body)  # remonta com as cores novas (e os ícones de copiar)
        bar.setValue(pos)
        self.quotes.restyle(t["css"]["muted"])
        st = app.style()
        for act, sp in ((self.act_back, QStyle.SP_ArrowBack), (self.act_fwd, QStyle.SP_ArrowForward)):
            icon = st.standardIcon(sp)
            if name == "escuro":  # ícones padrão são escuros: pinta com a cor do texto
                pm = icon.pixmap(32, 32)
                p = QPainter(pm)
                p.setCompositionMode(QPainter.CompositionMode_SourceIn)
                p.fillRect(pm.rect(), QColor(t["css"]["text"]))
                p.end()
                icon = QIcon(pm)
            act.setIcon(icon)
        self.theme_actions[name].setChecked(True)
        self.theme = name
        if save and self.persist:
            self.settings.setValue("theme", name)

    # -- disposição -----------------------------------------------------------------
    def set_layout(self, name: str, save: bool = True) -> None:
        """'abaixo': abonações embaixo do verbete; 'lado': verbete | abonações, lado a lado."""
        if name not in LAYOUTS:
            name = "abaixo"
        cur = self.layout_mode
        if cur and cur != name:
            self._split_states[cur] = self.split.saveState()
        restored = False
        state = self._split_states.get(name)
        if state is not None and cur != name:
            restored = self.split.restoreState(state)
        self.split.setOrientation(Qt.Horizontal if name == "lado" else Qt.Vertical)
        if not restored and cur != name:
            sizes = [500, 500] if name == "lado" else [600, 400]
            self.split.setSizes(sizes)
            # reaplica depois que a janela calcular o tamanho real (proporção: meio a meio / 60-40)
            QTimer.singleShot(0, lambda s=sizes, n=name: self.layout_mode == n and self.split.setSizes(s))
        self.quotes.set_compact(name == "lado")
        self.layout_actions[name].setChecked(True)
        self.layout_mode = name
        if save and self.persist:
            self.settings.setValue("layout", name)

    # -- estado ------------------------------------------------------------------
    def _restore(self) -> None:
        g = self.settings.value("geometry")
        if g is not None:
            self.restoreGeometry(g)
        legacy = self.settings.value("vsplit")  # versões anteriores: só havia "abaixo"
        for key in LAYOUTS:
            v = self.settings.value(f"split_{key}")
            if v is None and key == "abaixo":
                v = legacy
            if v is not None:
                self._split_states[key] = v
        self.set_layout(str(self.settings.value("layout", "abaixo")), save=False)
        z = int(self.settings.value("zoom", 0))
        if z:
            self.zoom(z)

    persist = True  # o modo de teste (--smoke) não grava preferências

    def closeEvent(self, ev) -> None:  # noqa: N802
        if self.persist:
            self.settings.setValue("geometry", self.saveGeometry())
            if self.layout_mode:
                self._split_states[self.layout_mode] = self.split.saveState()
                self.settings.setValue("layout", self.layout_mode)
            for key, state in self._split_states.items():
                self.settings.setValue(f"split_{key}", state)
            self.settings.setValue("zoom", self.zoom_level)
        super().closeEvent(ev)

    def zoom(self, step: int) -> None:
        self.zoom_level += step
        (self.entry.zoomIn(step) if step > 0 else self.entry.zoomOut(-step))
        self.quotes.zoom(step)

    def _stats_text(self) -> str:
        s = self.db.stats
        text = f"{render.fmt_n(s['verbetes'])} verbetes · {render.fmt_n(s['formas'])} formas"
        if s["trechos"]:
            text += f" · {render.fmt_n(s['trechos'])} trechos de {render.fmt_n(s['obras'])} obras"
        return text

    def welcome(self) -> str:
        if self.db.has_corpus:
            quotes = ("<li>No painel de abonações, a primeira aba mostra os trechos com a forma pesquisada; "
                      "a segunda, com todas as formas do lema. Nos textos lematizados, o lema é dado pelo "
                      "contexto: o <i>est</i> de <i>sum</i> não entra em <i>edo</i>. Marque <i>excluir formas "
                      "ambíguas</i> para deixar de fora os trechos em que o lema é só possível, e use o filtro "
                      "de período (clássico, tardio, medieval, moderno). Clique numa forma da tabela para ver "
                      "só os trechos dela.</li>"
                      "<li><b>Mais no painel:</b> embaixo de cada aba aparece quantos trechos há em cada "
                      "período (clique num período para filtrar). O botão <i>Concordância</i> mostra uma linha "
                      "por ocorrência, com a palavra no centro. Na aba de todas as formas, <i>Só os trechos "
                      "com</i> outra palavra deixa só os trechos em que as duas aparecem perto uma da outra "
                      "(<i>amor</i> e <i>patria</i>). O link <i>vocabulário</i> de cada trecho mostra as "
                      "palavras mais frequentes e as mais características da obra e do autor.</li>")
            if "cite_map" in self.db.tables:
                quotes += ("<li>No Lewis &amp; Short, as citações com link abrem o trecho citado nos "
                           "textos.</li>")
        else:
            quotes = "<li>Os textos das abonações ainda não foram incluídos nesta versão.</li>"
        grammar = ("<li><b>Gramática:</b> o botão <a href='g:'>Gramática</a> abre a gramática de Allen &amp; "
                   "Greenough (em inglês), com sumário, índice remissivo e glossário. As tabelas de "
                   "declinação e conjugação têm um link para a seção correspondente (a 1ª declinação "
                   "leva ao <a href='g:%C2%A740'>§ 40</a>), e o modo <i>Na gramática</i> pesquisa no texto "
                   "dela.</li>") if self.db.has_grammar else ""
        return (
            "<h1>Abonário Latino</h1>"
            "<p>Dicionário latino que reconhece as formas flexionadas e mostra a análise gramatical, "
            "as definições em português e em inglês e as tabelas de declinação e conjugação.</p>"
            "<h2>Como usar</h2><ul>"
            "<li>Digite qualquer palavra ou <b>forma flexionada</b>, com ou sem mácrons: "
            "<a href='w:amavissemus'>amavissemus</a>, <a href='w:cepit'>cepit</a>, "
            "<a href='w:rebus'>rebus</a>, <a href='w:est'>est</a>. O programa encontra o lema, diz "
            "que forma é e mostra as definições e a tabela.</li>"
            "<li>Também reconhece grafias variantes (<a href='w:michi'>michi</a>, "
            "<a href='w:celum'>celum</a>, <a href='w:adfero'>adfero</a>, <a href='w:amasti'>amasti</a>), "
            "<i>j</i> e <i>v</i> (<a href='w:juvenes'>juvenes</a> = iuvenes) e as enclíticas -que, -ne "
            "e -ve (<a href='w:virumque'>virumque</a>).</li>"
            "<li>Use <b>*</b> como coringa (<a href='w:*tio'>*tio</a>) ou escolha <i>Nas definições</i> "
            "para buscar nas definições em português e em inglês.</li>"
            "<li>As definições vêm de quatro fontes: Wikcionário, Faria (transcrição automática, sem "
            "revisão), Wiktionary e Lewis &amp; Short.</li>"
            f"{quotes}{grammar}"
            "<li><b>Abas:</b> <b>+</b> ou Ctrl+T abre uma aba nova; Ctrl+clique (ou o botão do meio do mouse) "
            "numa palavra a abre em outra aba; <b>clique duas vezes</b> numa palavra latina das definições "
            "para abri-la em outra aba; Alt+Enter na busca pesquisa numa aba nova; Ctrl+Tab passa para a "
            "próxima aba; Ctrl+W fecha a aba.</li>"
            "<li><b>Copiar:</b> o ícone ao lado do nome de cada fonte copia a palavra e a definição dela; "
            "o que fica ao lado da palavra copia a palavra e as definições de todas as fontes.</li></ul>"
            f"<p class='muted'>Base local: {self._stats_text()}.</p>"
        )

    # -- abas ------------------------------------------------------------------------
    def _set_title(self, text: str) -> None:
        """Título da janela e da aba atual (o nome da palavra aberta)."""
        self.setWindowTitle(f"{text} — Abonário Latino")
        i = self.tabbar.currentIndex()
        if i >= 0:
            self.tabbar.setTabText(i, text if len(text) <= 28 else text[:27] + "…")
            self.tabbar.setTabToolTip(i, text)
        if self._cur_tab is not None:
            self._cur_tab.title = text

    def _save_tab(self, st: TabState | None) -> None:
        """Guarda no caderninho da aba o que está na tela agora."""
        if st is None:
            return
        st.history, st.hpos = self.history, self.hpos
        st.res, st.key = self._cur_res, self._cur_key
        st.body = self._entry_body
        st.scroll = self.entry.verticalScrollBar().value()
        q = self.quotes
        st.quotes = (q.form, q.lemma or None, list(q.forms), q.query)
        st.quotes_tab = q.tabs.currentIndex()
        st.search_text = self.search.text()

    def _load_tab(self, st: TabState) -> None:
        """Reabre na tela o que o caderninho da aba guardou."""
        self._cur_tab = st
        self.history, self.hpos = st.history, st.hpos
        self._cur_res, self._cur_key = st.res, st.key
        if st.res is not None:
            self._rerender_entry(keep_scroll=False)
        else:
            self.set_entry(st.body)
        # volta à posição de leitura depois que o texto for desenhado
        QTimer.singleShot(0, lambda v=st.scroll, s=st: self._cur_tab is s
                          and self.entry.verticalScrollBar().setValue(v))
        if st.quotes:
            self.quotes.set_queries(*st.quotes)
            self.quotes.tabs.setCurrentIndex(st.quotes_tab)
        else:
            self.quotes.set_queries("", None, [])
        self.search.setText(st.search_text)
        self.setWindowTitle(f"{st.title} — Abonário Latino")
        if st.key:
            self._select_in_list(st.key)
        else:
            self.list.clearSelection()
        self._nav_buttons()

    def _select_in_list(self, key: str) -> None:
        """Rola a lista de verbetes até o verbete e o marca (se ele estiver na lista)."""
        heads = self.model.heads
        row = self.db.headword_position(key)
        letters = lemma_key(key)
        # verbetes com as mesmas letras ficam juntos (res publica, respublica): acha a chave exata
        while 0 <= row < len(heads) and heads[row][0] != key and lemma_key(heads[row][0]) == letters:
            row += 1
        if 0 <= row < len(heads) and heads[row][0] == key:
            idx = self.model.index(row)
            self.list.scrollTo(idx, QAbstractItemView.PositionAtCenter)
            self.list.setCurrentIndex(idx)

    def _tab_changed(self, i: int) -> None:
        if self._tab_loading or not (0 <= i < len(self.tab_states)):
            return
        st = self.tab_states[i]
        if st is self._cur_tab:
            return
        self._save_tab(self._cur_tab)
        self._load_tab(st)

    def _tab_moved(self, frm: int, to: int) -> None:
        self.tab_states.insert(to, self.tab_states.pop(frm))

    def _cycle_tab(self, step: int) -> None:
        n = self.tabbar.count()
        if n > 1:
            self.tabbar.setCurrentIndex((self.tabbar.currentIndex() + step) % n)

    def new_tab(self) -> int:
        """Abre uma aba nova com a página inicial e põe o cursor na busca."""
        self._save_tab(self._cur_tab)
        st = TabState(body=self.welcome())
        self.tab_states.append(st)
        self._tab_loading = True
        i = self.tabbar.addTab("Início")
        self.tabbar.setCurrentIndex(i)
        self._tab_loading = False
        self._load_tab(st)
        self.search.setFocus()
        return i

    def close_tab(self, k: int) -> None:
        """Fecha a aba k; a última não fecha: volta para a página inicial."""
        if not (0 <= k < len(self.tab_states)):
            return
        if len(self.tab_states) == 1:
            st = TabState(body=self.welcome())
            self.tab_states[0] = st
            self.tabbar.setTabText(0, "Início")
            self.tabbar.setTabToolTip(0, "")
            self._load_tab(st)
            return
        closing_current = self.tab_states[k] is self._cur_tab
        self._tab_loading = True
        del self.tab_states[k]
        self.tabbar.removeTab(k)
        self._tab_loading = False
        if closing_current:
            self._load_tab(self.tab_states[self.tabbar.currentIndex()])

    # -- navegação --------------------------------------------------------------------
    def _nav_buttons(self) -> None:
        self.act_back.setEnabled(self.hpos > 0)
        self.act_fwd.setEnabled(self.hpos < len(self.history) - 1)

    def _push(self, kind: str, value: str) -> None:
        if self.hpos >= 0 and self.history[self.hpos] == (kind, value):
            return
        self.history = self.history[: self.hpos + 1] + [(kind, value)]
        self.hpos = len(self.history) - 1
        self._nav_buttons()

    def go_history(self, step: int) -> None:
        i = self.hpos + step
        if 0 <= i < len(self.history):
            self.hpos = i
            kind, value = self.history[i]
            self._open(kind, value, push=False)
            self._nav_buttons()

    def _open(self, kind: str, value: str, push: bool = True) -> None:
        if kind == "w":
            self.navigate(value, push)
        elif kind == "l":
            self.open_key(value, push)
        elif kind == "d":
            self.search_defs(value, push)
        elif kind == "g":
            self.open_grammar(value, push)
        elif kind == "gs":
            self.search_grammar(value, push)
        elif kind in ("v", "va"):
            self.open_vocabulary(kind, value, push)

    def scroll_list(self, text: str) -> None:
        t = text.strip()
        if t and not any(c in t for c in "*?"):
            row = min(self.db.headword_position(t), self.model.rowCount() - 1)
            if row >= 0:
                idx = self.model.index(row)
                self.list.scrollTo(idx, QAbstractItemView.PositionAtTop)
                self.list.setCurrentIndex(idx)

    def list_open(self, idx, new_tab: bool = False) -> None:
        key = self.model.heads[idx.row()][0]
        if new_tab:
            self.new_tab()
        self.open_key(key)

    def do_search(self, new_tab: bool = False) -> None:
        q = self.search.text().strip()
        if not q:
            return
        if new_tab:  # Alt+Enter: pesquisa numa aba nova
            self.new_tab()
            self.search.setText(q)
        if self.mode.currentData() == "defs":
            self.search_defs(q)
        elif self.mode.currentData() == "gram":
            self.search_grammar(q)
        else:
            self.navigate(q)

    def on_link(self, kind: str, value: str) -> None:
        if kind == "w":
            self.search.setText(value)
            self.navigate(value)
        elif kind == "l":
            self.open_key(value)
        elif kind == "f":
            self.quotes.show_form(value)
        elif kind == "copy":
            self.copy_definition(value)
        elif kind == "g":
            self.open_grammar(value)
        elif kind in ("v", "va"):
            self.open_vocabulary(kind, value)
        elif kind == "cite":
            self.open_cite(value)

    def on_link_new_tab(self, kind: str, value: str) -> None:
        """Ctrl+clique ou botão do meio num link: palavras, seções da gramática e vocabulários abrem
        numa aba nova."""
        if kind in ("w", "l", "g", "v", "va"):
            self.new_tab()
        self.on_link(kind, value)

    def open_cite(self, value: str) -> None:
        """Citação do Lewis & Short: o trecho citado, no contexto, com a palavra do verbete destacada."""
        sid, _, ok = value.partition(".")  # <trecho>.<1 = palavra achada no trecho, 0 = só o local>
        s = self.db.sentence(int(sid)) if sid.isdigit() else None
        if s is None:
            return
        q = self.quotes
        lk = "" if len(WORD_RE.findall(q.lemma)) != 1 else lemma_key(q.lemma)
        termset = set(q.forms) | (set(self.db.derived_forms(lk)) if lk else set())
        note = ("" if ok != "0" else "A palavra não foi encontrada neste trecho: a citação pode seguir outra "
                "numeração da obra. O trecho mostrado é o do local citado.")
        dlg = ContextDialog(self.db, s, termset, self, note=note)
        dlg.setWindowTitle("Trecho citado no Lewis & Short")
        dlg.exec()

    def _rerender_entry(self, keep_scroll: bool = True) -> None:
        if self._cur_res is None:
            return
        bar = self.entry.verticalScrollBar()
        pos = bar.value() if keep_scroll else 0
        html, _, _ = render.entry_html(self.db, self._cur_res)
        self.set_entry(html)
        bar.setValue(pos)

    def navigate(self, query: str, push: bool = True) -> None:
        res = self.lookup.resolve(query)
        if push:
            self._push("w", query)
        if res.found:
            self.show_entry(res)
            return
        self._cur_res = None
        self._cur_key = None
        self.set_entry(render.not_found_html(self.db, res))
        self.quotes.set_queries("" if res.wildcard else res.query, None, [], res.query)
        self._set_title(query)
        self.list.clearSelection()

    def open_key(self, key: str, push: bool = True) -> None:
        """Abre um verbete pela chave (lista de verbetes, links l: e histórico)."""
        if push:
            self._push("l", key)
        self.show_entry(self.lookup.open_key(key))

    def show_entry(self, res: LookupResult) -> None:
        self._cur_res = res
        self._cur_key = res.key
        html, forms, freq = render.entry_html(self.db, res)
        self.set_entry(html)
        lemma = res.main[0].lemma
        attested = [f for f in forms if freq.get(f)]
        self.quotes.set_queries(res.query, lemma, attested, res.query)  # o painel dobra a forma
        self._select_in_list(res.key)
        self._set_title(lemma)

    def search_defs(self, query: str, push: bool = True) -> None:
        if push:
            self._push("d", query)
        self._cur_res = None
        self._cur_key = None
        keys = self.db.search_definitions(query)
        self.set_entry(render.definitions_html(self.db, query, keys))
        self._set_title(f"“{query}” nas definições")

    # -- gramática ---------------------------------------------------------------------
    def _grammar_button(self) -> None:
        """Botão Gramática: o sumário (com Ctrl, numa aba nova)."""
        if QGuiApplication.keyboardModifiers() & Qt.ControlModifier:
            self.new_tab()
        self.open_grammar("")

    def open_grammar(self, value: str = "", push: bool = True) -> None:
        """Gramática: o sumário (""), uma página pelo nome ("1st-conjugation", com "#âncora" opcional)
        ou pelo § ("§184", "184.a"), já rolada até o §."""
        if push:
            self._push("g", value)
        self._cur_res = None
        self._cur_key = None
        ref, _, anchor = value.partition("#")
        sec = ref.lstrip("§").strip().split(".")[0]
        title = "Gramática"
        if not ref:
            body = render.grammar_toc_html(self.db)
        else:
            page = self.db.grammar_page(ref)
            if page is None:
                body = (f'<h1>Gramática</h1><p class="muted">Seção não encontrada: {render.e(ref)}. Os §§ '
                        "607–629 (métrica) não fazem parte da edição do DCC.</p>")
            else:
                body, title = render.grammar_page_html(self.db, page), f"{page[2]} — gramática"
                first = page[3].split(",")[0]
                if sec.isdigit() and not anchor and sec != first:  # o 1º § da página: fica no topo
                    anchor = f"s{int(sec)}"
        self.set_entry(body)
        self._set_title(title)
        self.list.clearSelection()
        if anchor:
            QTimer.singleShot(0, lambda a=anchor: self.entry.scrollToAnchor(a))

    def search_grammar(self, query: str, push: bool = True) -> None:
        if push:
            self._push("gs", query)
        self._cur_res = None
        self._cur_key = None
        self.set_entry(render.grammar_search_html(query, self.db.search_grammar(query)))
        self._set_title(f"“{query}” na gramática")
        self.list.clearSelection()

    # -- vocabulário -------------------------------------------------------------------
    def open_vocabulary(self, kind: str, value: str, push: bool = True) -> None:
        """Vocabulário de uma obra ("v", id da obra) ou de todas as obras de um autor ("va", id do autor)."""
        works = []
        if kind == "v" and value.isdigit() and int(value) in self.db.works:
            works = [self.db.works[int(value)]]
        elif kind == "va" and value.isdigit():
            works = self.db.author_works(int(value))
        if not works:
            return
        if push:
            self._push(kind, value)
        self._cur_res = None
        self._cur_key = None
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            total, top, key = self.db.vocabulary([w.id for w in works])
        finally:
            QApplication.restoreOverrideCursor()
        w = works[0]
        if kind == "v":
            title, about = w.title, f"{render.e(w.citation())}."
            others = self.db.author_works(w.author_id) if w.author_id else []
            more = (f'<a href="va:{w.author_id}">Vocabulário de todas as obras de {render.e(w.author)}</a> '
                    f'<span class="muted">({len(others)} obras)</span>' if len(others) > 1 else "")
        else:
            title, about = w.author or "Autor desconhecido", f"{len(works)} obras."
            more = "Obras: " + " · ".join(f'<a href="v:{x.id}">{render.e(x.title)}</a>' for x in works)
        self.set_entry(render.vocabulary_html(self.db, title, about, total, top, key, more))
        self._set_title(f"Vocabulário: {title}")
        self.list.clearSelection()

    def about(self) -> None:
        QMessageBox.about(
            self, "Fontes e licenças",
            f"<h3>Abonário Latino {__version__}</h3>"
            "<p>Dicionário latino offline: análise das formas flexionadas, definições, tabelas de "
            "declinação e conjugação e abonações.</p>"
            "<p><b>Somente para uso não comercial.</b> Parte dos textos das abonações (coleção DigiLibLT) "
            "tem licença CC BY-NC-SA 4.0; por isso o Abonário Latino e os seus dados só podem ser usados "
            "e distribuídos sem fins comerciais.</p><ul>"
            "<li><b>Wiktionary</b> (en.wiktionary.org), extração kaikki.org: formas flexionadas, tabelas, "
            "grafias variantes e definições em inglês — CC BY-SA 4.0.</li>"
            "<li><b>Wikcionário</b> (pt.wiktionary.org), extração kaikki.org — CC BY-SA 4.0.</li>"
            "<li><b>Lewis &amp; Short</b>, <i>A Latin Dictionary</i> (1879), edição digital da Perseus "
            "Digital Library — CC BY-SA 4.0.</li>"
            "<li><b>Faria</b>, <i>Dicionário Escolar Latino-Português</i> (Ernesto Faria, MEC, 1962), "
            "transcrição automática por IA do projeto Dicionarios-Latim (Fabio3rs), publicada por ele como "
            "CC0 1.0. A transcrição não foi revisada: pode haver erros de leitura e verbetes faltando. O "
            "texto original de 1962 pode ainda ter direitos autorais no Brasil.</li>"
            "<li><b>Collatinus</b>: regras de assimilação de prefixos e de contração "
            "(assimilations.la e contractions.la) — GNU GPL versão 3.</li>"
            "<li><b>Gramática: Allen and Greenough</b>, <i>New Latin Grammar for Schools and Colleges</i> "
            "(1903), edição digital de Meagan Ayer, Dickinson College Commentaries (2014), com base na "
            "digitalização do Perseus — CC BY-SA 3.0. Os §§ 607–629 (métrica) não fazem parte dessa "
            "edição. As imagens das tabelas foram reduzidas.</li>"
            "<li><b>Abonações — textos lematizados</b> do projeto latin-lemmatized-texts (lascivaroma), "
            "lematizados automaticamente pelo Pie-Extended (modelo LASLA); anotações CC BY-SA 4.0. Cada "
            "texto tem a licença da sua coleção: Perseus Digital Library, Open Greek and Latin e "
            "lascivaroma — CC BY-SA 4.0; DigiLibLT — CC BY-NC-SA 4.0; MGH — CC BY 4.0. "
            "<b>Sem licença explícita</b> (a coleção não declara licença para o texto digitado): Vulgata "
            "(theobi), LacusCurtius (Bill Thayer), Corpus Corporum, Droit romain, horatius.net, The Latin "
            "Library, Musisque Deoque, Remacle, ALIM, CSL e Bolton.</li>"
            "<li><b>Abonações — Wikisource latina</b> (la.wikisource.org, cópia de 01/12/2026): textos em "
            "domínio público; conteúdo do site sob CC BY-SA 4.0. Os lemas desses textos vêm do dicionário "
            "de formas, não de um lematizador. Ficaram de fora os autores que já estão nos textos "
            "lematizados, as Bíblias (Vulgata, Codex Amiatinus e a de Castellio), dicionários e traduções "
            "posteriores a 1900.</li></ul>"
            "<p>O Abonário Latino é derivado do Abonário e é software livre, sob a GNU GPL versão 3.</p>")
