"""What songs are about, from their lyrics, whatever the language.

The model is multilingual-e5-base (Wang and others, Microsoft, 2024). It turns a text into 768 numbers that are alike
for texts that mean alike, also when one is in Portuguese and the other in English. The lyrics stay on this computer.
"""
import os
import re
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import numpy as np

from .. import lyrics
from .store import text_mark

VERSION = 1  # raise it when describe() or clean() changes, and everything is read again
SIZE = 768
PAGE, PAGES = 380, 3  # how many pieces of words the model reads at once, and how many pages of a song
SHORTEST = 30  # words; below that there is little to go by
TOGETHER = max(1, min(6, (os.cpu_count() or 2) // 2))  # songs read at once, one thread each


def clean(text):
    """The words that are sung, each line once: a chorus sung six times isn't six times as important."""
    lines, seen = [], set()
    for line in text.splitlines():
        line = re.sub(r"\[[^\]]*\]|<\d+:[\d.]+>", " ", line)      # times, and marks like [Chorus]
        line = re.sub(r"\(?\bx ?\d+\b\)?|\b\d+x\b", " ", line, flags=re.I)  # (x2)
        line = " ".join(line.split()).strip("♪ ")
        key = re.sub(r"\W+", "", line.lower())
        if key and key not in seen:
            seen.add(key)
            lines.append(line)
    return "\n".join(lines)


# What songs can be about, described in both languages. The regions of the lyrics map are named after them.
THEMES = {
    "being in love": ("a love song about being in love with you", "uma canção de amor, estou apaixonado por você"),
    "heartbreak": ("heartbreak after a breakup, you left me and I miss you",
                   "coração partido, você foi embora e eu sinto saudade"),
    "desire": ("desire, seduction and sex, your body next to mine", "desejo, sedução e sexo, seu corpo junto do meu"),
    "partying": ("partying, dancing and drinking all night", "festa, dançar e beber a noite inteira"),
    "street life": ("life in the hood, crime, guns, drugs and the police",
                    "vida na quebrada, crime, armas, drogas e polícia"),
    "injustice": ("social injustice, poverty, racism and protest against the system",
                  "injustiça social, pobreza, racismo e protesto contra o sistema"),
    "money and success": ("money, fame, luxury and success", "dinheiro, fama, luxo e sucesso"),
    "rap skills": ("boasting that my rhymes and flow are better than yours",
                   "minhas rimas e meu flow são melhores que os seus"),
    "faith": ("God, faith, prayer and salvation", "Deus, fé, oração e salvação"),
    "death": ("death, grief and losing someone", "morte, luto e perder alguém"),
    "loneliness": ("loneliness and sadness, I am alone", "solidão e tristeza, estou sozinho"),
    "inner struggle": ("anxiety, depression and the voices in my head",
                       "ansiedade, depressão e as vozes na minha cabeça"),
    "keeping going": ("never give up, keep fighting, better days will come",
                      "nunca desistir, continuar lutando, dias melhores virão"),
    "nature": ("the sea, the sun, the rain, flowers and the forest", "o mar, o sol, a chuva, as flores e a floresta"),
    "roots": ("my homeland, my people, ancestors and Africa", "minha terra, meu povo, ancestrais e a África"),
    "family": ("my mother, my father, my children and growing up", "minha mãe, meu pai, meus filhos e a infância"),
    "friendship": ("friends who stand by each other", "amigos que estão sempre juntos"),
    "on the road": ("travelling, the road, leaving town", "viajar, a estrada, deixar a cidade"),
    "war": ("war, soldiers and bombs, the wish for peace", "guerra, soldados e bombas, o desejo de paz"),
    "getting high": ("smoking weed and getting high", "fumar maconha e ficar chapado"),
    "dreams": ("strange dreams, visions and fantasy", "sonhos estranhos, visões e fantasia"),
    "time passing": ("time goes by, memories of the past, growing old",
                     "o tempo passa, lembranças do passado, envelhecer"),
    "anger": ("anger, hate and revenge", "raiva, ódio e vingança"),
    "music itself": ("singing, playing the guitar, the music and the samba",
                     "cantar, tocar violão, a música e o samba"),
    "freedom": ("being free, breaking the chains", "ser livre, quebrar as correntes"),
}

COMMON = {
    "pt": ("que não nao você eu um uma pra pro mas meu minha é tá com por seu são quem ela ele mais já vai tem "
           "foi").split(),
    "en": "the you i and to my it in that me don't is of on your i'm we be for all but with this was they what".split(),
    "es": "el los las una y en mi tu yo porque pero qué está más del te que con por mí eres quiero".split(),
}
COMMON = {name: frozenset(common) for name, common in COMMON.items()}


def language(text):
    """'pt', 'en', 'es', or 'other', by the small words that every text in a language has."""
    words = re.findall(r"[^\W\d_]+(?:['’][^\W\d_]+)?", text.lower().replace("’", "'"))
    share = {name: sum(w in common for w in words) / max(len(words), 1) for name, common in COMMON.items()}
    best = max(share, key=share.get)
    return best if share[best] >= 0.1 else "other"


def texts(lib):
    """The lyrics in the library that are long enough to be about something, by song."""
    rows = lib.conn.execute("SELECT track_id, text FROM lyrics WHERE text IS NOT NULL AND text<>''")
    cleaned = ((r["track_id"], clean(r["text"])) for r in rows)
    return {id_: text for id_, text in cleaned if len(text.split()) >= SHORTEST}


def sung_lines(lib, track_id):
    """[start, end, line] in seconds for each line of a song, if its lyrics say when they are sung."""
    row = lib.conn.execute("SELECT text, shift FROM lyrics WHERE track_id=? AND timed=1 AND still=0",
                           (track_id,)).fetchone()
    lines = [(max(0.0, at + row["shift"]), line.strip("♪ ")) for at, line in lyrics.parse(row["text"])] if row else []
    ends = [at for at, _ in lines[1:]] + [float("inf")]
    return [[round(at, 2), round(min(end, at + 8), 2), line]
            for (at, line), end in zip(lines, ends) if line and end > at]


@lru_cache(maxsize=1)
def _model(folder):
    import onnxruntime
    import sentencepiece

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    return (onnxruntime.InferenceSession(str(folder / "multilingual-e5-base.onnx"), options,
                                         providers=["CPUExecutionProvider"]),
            sentencepiece.SentencePieceProcessor(model_file=str(folder / "sentencepiece.bpe.model")))


def numbered(pieces):
    """The model counts pieces from one later than sentencepiece, whose unknown (0) is its 3."""
    return [p + 1 if p else 3 for p in pieces]


def describe(text, folder):
    """What a text is about: the average of its pages, each of length one."""
    session, splitter = _model(folder)
    prefix, pieces = numbered(splitter.encode("query:")), numbered(splitter.encode(text))
    pages = [pieces[at:at + PAGE] for at in range(0, len(pieces), PAGE)][:PAGES]
    total = np.zeros(SIZE)
    for page in pages:
        ids = np.array([[0, *prefix, *page, 2]], np.int64)
        words = session.run(None, {"input_ids": ids, "attention_mask": np.ones_like(ids)})[0][0]
        heard = words.mean(axis=0)
        total += heard / np.linalg.norm(heard) * len(page)
    return (total / np.linalg.norm(total)).astype(np.float32)


def still_to_read(lib, store):
    known = store.meanings()
    return {m: text for m, text in ((text_mark(VERSION, t), t) for t in texts(lib).values()) if m not in known}


def read(lib, store, folder, count=lambda done, total: None):
    """Read the lyrics that are new, and the descriptions of the themes."""
    todo = still_to_read(lib, store)
    known = store.meanings()
    for text in (text for both in THEMES.values() for text in both):
        if (mark := text_mark(VERSION, text)) not in known:
            todo[mark] = text
    if not todo:
        return
    _model(folder)  # once, before the threads need it
    with ThreadPoolExecutor(TOGETHER) as pool:
        for n, (mark, meaning) in enumerate(zip(todo, pool.map(lambda text: describe(text, folder), todo.values())), 1):
            store.save_meaning(mark, meaning.tobytes())
            count(n, len(todo))


def read_songs(lib, store):
    """({song: (meaning, language)}, what the model makes of THEMES: theme, language, numbers); ({}, None) without
    any."""
    known = {mark: np.frombuffer(meaning, np.float32) for mark, meaning in store.meanings().items()}
    themes = [[known.get(text_mark(VERSION, text)) for text in both] for both in THEMES.values()]
    if any(m is None for both in themes for m in both):
        return {}, None
    return ({id_: (known[mark], language(text)) for id_, text in texts(lib).items()
             if (mark := text_mark(VERSION, text)) in known}, np.array(themes))
