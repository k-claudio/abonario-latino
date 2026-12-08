# Abonário Latino

Dicionário latino offline para Windows, com abonações. Reconhece qualquer forma flexionada
(*amavissemus* → *amō*) e mostra:

- a análise gramatical e as tabelas de declinação e conjugação, com link para a gramática;
- as definições do Wikcionário, do Faria, do Wiktionary e do Lewis & Short;
- trechos de autores latinos de todos os períodos com a forma pesquisada ou com todas as formas do lema.

Recursos do painel de abonações e do dicionário:

- contagem de trechos por período, com filtro;
- concordância (KWIC);
- duas palavras perto uma da outra;
- vocabulário de uma obra ou de um autor;
- citações do Lewis & Short que abrem o trecho citado.

A gramática embutida é a de Allen & Greenough.

## Instalar

Baixe o instalador na página de [Releases](../../releases) e rode-o. Ele instala só para o
usuário, sem pedir senha de administrador.

Requisitos: Windows 10 ou 11 de 64 bits e cerca de 1,6 GB livres.

## Fontes e licenças

| Parte | Fonte | Licença |
|---|---|---|
| Formas e lemas | kaikki.org (Wiktionary) | CC BY-SA 4.0 |
| Definições em português | Wikcionário | CC BY-SA 4.0 |
| Definições em português | Faria, 1962 (transcrição automática, sem revisão) | veja o programa |
| Definições em inglês | Wiktionary | CC BY-SA 4.0 |
| Definições em inglês | Lewis & Short (Perseus) | CC BY-SA 4.0 |
| Gramática | Allen & Greenough, edição do DCC | CC BY-SA 3.0 |
| Variantes de grafia | Collatinus | GPL-3.0 |
| Textos lematizados | lascivaroma/latin-lemmatized-texts | a licença de cada coleção |
| Outros textos | Wikisource latina | domínio público / CC BY-SA |

Parte dos textos é CC BY-NC-SA 4.0 (DigiLibLT e outras coleções). Por isso o programa é
**só para uso não comercial**. A lista completa, coleção por coleção, está no próprio
programa, em "Fontes e licenças".

O código é GPL-3.0 (arquivo `LICENSE`).

## Reconstruir

O banco (`data/abonario_latino.db`, ~1,3 GB) e os downloads (`cache/`) não estão no
repositório. Eles são gerados pelos scripts de `build/`, nesta ordem, com Python 3.12 e
`pip install -r requirements.txt`:

1. `fetch.py kaikki`, `fetch.py lexica` e `fetch.py corpus`: os downloads. O Wikcionário em
   português sai do cache do Abonário em português (`../Abonario/cache`).
2. `build_lexicon.py`: as formas e os lemas.
3. `build_dictionary.py`: os verbetes e as citações do Lewis & Short.
4. `build_corpus.py`: as abonações (cerca de 40 minutos).
5. `build_cites.py`: liga as citações aos trechos. Rode de novo a cada reconstrução do corpus.
6. `fetch_grammar.py` e `build_grammar.py`: a gramática.
7. `finalize.py`: VACUUM e relatório.

Depois do `finalize.py`, reconstruir o corpus exige rodar antes o `build_lexicon.py`.

Para empacotar, rode `make_portable.py` (programa e .zip em `release/`) e depois
`make_installer.py` (instalador, com o Inno Setup 6 ou 7).

Testes: `python -m pytest -q tests`.
