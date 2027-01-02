# musiclib – guia de instalação e uso (Windows)

O **musiclib** junta num lugar só as suas músicas: playlists do Spotify, playlists do YouTube e as pastas de mp3 que você já tem no computador. Ele tem um player embutido, baixa o que estiver faltando, acha músicas duplicadas e muito mais. É grátis e não precisa de login no Spotify nem no YouTube.

> Este guia é para quem **só quer usar** o programa. Para a lista completa de recursos, veja o [README](../README.md).

---

## 1. O que você precisa

| Programa | Para quê | Obrigatório? |
|---|---|---|
| **Python 3.10 ou mais novo** | roda o musiclib | sim |
| **ffmpeg** | converter o que for baixado em mp3 | só para *baixar* músicas |

Tudo é gratuito. Não precisa instalar nada na mão: o `Instalar.bat` (passo 2) cuida do Python, do ffmpeg e do resto.

---

## 2. Instalar

### 2.1 Baixar o musiclib

**Opção A – sem Git (mais simples):**
1. Abra <https://github.com/xBetex/music-library>
2. Clique no botão verde **Code → Download ZIP**.
3. Extraia o ZIP numa pasta que você vá lembrar, por exemplo `C:\musiclib` (não rode de dentro do ZIP).

**Opção B – com Git:**

```powershell
git clone https://github.com/xBetex/music-library.git C:\musiclib
```

### 2.2 Rodar o instalador

Dentro da pasta, dê **duplo clique em `Instalar.bat`**. Ele faz tudo sozinho, uma vez só:

1. procura o **Python** (se não achar, instala com o `winget`; nesse caso feche a janela e dê duplo clique em `Instalar.bat` de novo);
2. instala as **dependências** do programa (precisa de internet; pode levar alguns minutos);
3. instala o **ffmpeg** se não encontrar (usado só para baixar músicas);
4. pergunta se você quer um **atalho "musiclib" na Área de Trabalho** (responda Enter para sim).

No final aparece "Pronto!". Se aparecer algum erro em vermelho, confira a internet e rode `Instalar.bat` outra vez.

> **Se o Windows avisar "O Windows protegeu o computador"**, clique em *Mais informações → Executar assim mesmo*. É só um script de texto; você pode abrir o `Instalar.bat` no Bloco de Notas para ver o que ele faz.

### 2.3 Instalação manual (só se o instalador não funcionar)

No **PowerShell**:

```powershell
winget install Python.Python.3.12
winget install Gyan.FFmpeg
```

Feche e abra o PowerShell de novo, confira com `python --version` e `ffmpeg -version`, e então:

```powershell
cd C:\musiclib
pip install -e ".[art,presence]"
```

Se o `python` abrir a Microsoft Store ou disser que não foi encontrado, instale pelo site <https://www.python.org/downloads/> e **marque a caixinha "Add python.exe to PATH"** na primeira tela do instalador.

---

## 3. Abrir o programa

Dê **duplo clique em `MusicLibrary.bat`** (ou no atalho da Área de Trabalho), dentro da pasta `C:\musiclib`. A janela do musiclib abre.

Sem o atalho: clique com o botão direito no `MusicLibrary.bat` → *Enviar para → Área de trabalho (criar atalho)*.

**Fixar na barra de tarefas:** com o programa aberto, clique com o botão direito no ícone dele na barra de tarefas → **Fixar na barra de tarefas**. Daí em diante é só clicar nesse ícone. Se o musiclib já estiver aberto (mesmo escondido na bandeja), o clique traz a janela de volta em vez de abrir outra cópia. Se você mudar a pasta do programa de lugar ou atualizar o Python, desafixe e fixe de novo.

Se nada abrir, rode no PowerShell para ver o erro:

```powershell
cd C:\musiclib
python -m musiclib.gui
```

Os seus dados ficam no arquivo **`library.db`**, dentro da pasta do programa. Ele é criado sozinho na primeira vez. O programa **faz uma cópia dele por dia** e guarda as últimas sete (seção 5).

---

## 4. Primeiros passos

Os nomes dos menus estão em inglês, como no programa. Pelo teclado: **Alt + a letra do menu** abre o menu (`F` File, `P` Playlists, `L` Library, `O` Online, `D` Download, `Y` Player, `V` View, `H` Help); as letras aparecem sublinhadas enquanto o Alt está pressionado. Com um menu aberto, as setas andam pelos itens (→ abre um submenu ou passa para o próximo menu, ← volta), **Enter** escolhe, **Esc** fecha e uma letra pula para o item que começa com ela. Com o mouse, apontar para outro nome da barra troca de menu e clicar fora fecha.

### 4.1 Trazer suas playlists

- **File → Import Spotify URL…** e cole o link de uma playlist *pública* do Spotify (`https://open.spotify.com/playlist/...`).
- **File → Import YouTube URL…** para playlists do YouTube.

Cada importação roda em segundo plano; a barra de progresso aparece embaixo. As playlists entram na lista e as músicas aparecem na tabela.

> Para uma playlist ser importada ela precisa ser **pública**. No Spotify: playlist → `…` → *Tornar pública*.

- **File → Import Spotify profile URL…**: cole o link de um *perfil* (`open.spotify.com/user/...`) para importar de uma vez as playlists públicas dele (o Spotify mostra só cerca de 10 por perfil sem login).

### 4.2 Ligar as músicas que você já tem

**File → Scan folder…** e escolha a pasta onde estão seus mp3. O programa descobre qual arquivo é de qual música (pelas tags ou pelo nome `Artista - Título.mp3`). Na tabela, a coluna de arquivo local passa a mostrar o que você já tem.

No final, o programa pergunta se quer **vigiar essa pasta**. Diga que sim e não precisa escanear de novo: as músicas que você colocar nela **aparecem sozinhas** em alguns segundos, também as que você colocou com o programa fechado. Arquivos que você mudar de lugar ou renomear continuam com a mesma música (reproduções e playlists), e os apagados aparecem como faltando. As pastas vigiadas ficam em **File → Music folders…**, onde dá para adicionar outras ou parar de vigiar.

### 4.3 Baixar o que falta

1. Escolha uma playlist na lista da esquerda e o filtro **Missing** (faltando).
2. Menu **Download → Download missing…**: abre uma lista com as músicas que faltam. **Escolha quais baixar** (clique, Ctrl/Shift para várias, ou *Select all* / *Select none*) e clique em *Download*. As que você já tinha destacado na tabela vêm marcadas. O botão acima da lista que diz quantas faltam (por exemplo **⬇ 12 missing**) faz o mesmo com as músicas que estão na tela.
3. Escolha a pasta de destino e confirme.
4. As músicas baixam como mp3 com capa e tags. Quem falhar fica anotado: use **Download → Retry failed downloads…** depois. Ele mostra a lista das que falharam, com a playlist de cada uma e o motivo (YouTube recusou, restrição de idade, nenhum vídeo bateu…); as da playlist aberta já vêm marcadas, e você escolhe quais tentar de novo.

Se você apagar (ou mover) músicas baixadas pelo Explorer, o programa percebe sozinho, ao abrir ou quando você volta para a janela dele: elas passam a aparecer como faltando (*Missing*) e o **Download missing** baixa de novo. Músicas num HD externo desconectado não são esquecidas.

Para apagar músicas do computador pelo próprio programa: botão direito nelas → **Delete file from computer…** (ou **Library → Delete selected songs' files…**). O arquivo vai para a **Lixeira**, de onde dá para restaurar, e a música continua na biblioteca e nas playlists, como faltando, então o **Download missing** baixa de novo. Se ela estiver tocando, para antes. Ao apagar uma playlist, marque **Also delete the files…** para mandar para a Lixeira também os arquivos das músicas que não estão em nenhuma outra playlist.

Baixe apenas o que você tem direito de baixar.

Se os downloads começarem a falhar, use **Download → Update yt-dlp…**: o YouTube muda sempre, e o yt-dlp (que faz os downloads) precisa estar em dia. Quando o seu tem mais de 60 dias, o programa oferece a atualização antes de baixar.

### Baixar várias playlists de uma vez

1. Abra a página **Playlists** (**Ctrl + 2**) ou a aba **Playlists** à direita e selecione várias playlists com **Ctrl** ou **Shift** + clique. O campo de filtro ajuda a achar playlists.
2. Clique com o botão direito numa delas → **Download N playlists (one folder each)…**.
3. A lista mostra tudo o que falta, com a pasta de cada música. Desmarque o que não quiser e clique em **Download**.
4. Escolha a pasta de destino. **Cada playlist vai para a sua própria pasta**, com um arquivo `.m3u` dentro. Uma música que está em duas playlists é baixada uma vez só, na primeira.
5. Se forem **mais de 500 músicas**, o programa avisa o total e o espaço aproximado em disco, e a resposta padrão é *Não*. Dá para **cancelar** pela barra de status; o que já foi baixado fica.

### 4.4 Ouvir

- A lista mostra **todas** as músicas, por maior que seja a biblioteca (ela desenha só as linhas que aparecem na tela, então 40 mil músicas rolam, ordenam e buscam tão rápido quanto 40). Na lista: **↑ / ↓**, **Page Up / Page Down**, **Home / End** andam (com **Shift**, selecionam do ponto onde você estava); **Ctrl + A** seleciona todas; **Ctrl + clique** marca ou desmarca uma, **Shift + clique** marca um trecho.
- A **busca** (campo *Search*) ignora acentos, maiúsculas e a ordem das palavras: *legiao tempo* acha *Legião Urbana - Tempo Perdido*. Ela procura no artista, no título, no álbum, nas playlists e nos donos, e roda quando você para de digitar (ou ao apertar **Enter**). **Ctrl + F** leva direto a ela.
- **Busca inteligente**: os termos das playlists inteligentes também valem na busca, sozinhos ou com palavras: **local unplayed:90d** (tem arquivo e não é ouvida há 90 dias), **blue year:1990..1999**, **artist:legiao plays:0**. O botão **★ Save**, ao lado, guarda a busca (com os filtros em uso) como playlist inteligente: é só dar um nome. Todos os termos estão em **Help → Smart playlist query help**.
- Os **detalhes da música** selecionada (duração, quantas vezes foi ouvida, gênero, playlists) ficam embaixo da capa, à direita. Pare o mouse sobre a linha das playlists para ver todas. As músicas **sem arquivo** aparecem em cinza na lista.
- **Filtrar por playlist ou dono**: as caixas **Playlist** e **Owner** (**Ctrl + P** e **Ctrl + O**) abrem uma lista em que você digita parte do nome. A de playlists também acha pelo dono e mostra quantas músicas cada uma tem. O **×** limpa o filtro.
- **Favoritas**: **Ctrl + D**, o botão direito (*Add to favourites*) ou o coração ao lado dos botões do player marcam a música com ♥. Na primeira, o programa cria a playlist inteligente **★ Favourites**, com todas elas. A página **♥ Favourites** (**Ctrl + 5**) mostra só as favoritas, com busca e filtros próprios.
- **Corrigir os dados de uma música**: botão direito → **Edit details…** (ou **Ctrl + E**) muda título, artista, álbum, ano, gênero e número da faixa, também dentro do arquivo, para os outros players verem. **Save and next song** (**Ctrl + Enter**) salva e passa para a próxima da lista. Com várias músicas selecionadas (ou pelo botão direito num álbum), o que você digitar vale para todas e o resto fica como está. **Library → Undo the last change of details** desfaz, enquanto o programa estiver aberto.
- **Duplo clique** numa música toca ela. Músicas sem arquivo local abrem o link no Spotify/YouTube.
- **Espaço** pausa/toca. **Ctrl + →** próxima, **Ctrl + ←** anterior.
- Menu **Player → Audio output** troca a saída de áudio (caixas, fone).
- **Fechar a janela (X) não fecha o programa**: ele vai para a **bandeja do sistema** (perto do relógio) e a música continua. Clique no ícone da bandeja para abrir de novo; botão direito nele: tocar/pausar, próxima, anterior, aleatória e **Quit** (sair de verdade). Para o X fechar mesmo, desmarque **View → Close button hides the window to the tray**.
- **Mini player**: o botão **Mini**, ao lado do volume (ou **Ctrl + M**), troca a janela grande por uma pequena, com capa, música e botões. O alfinete dela deixa a janela sempre por cima das outras, ou não; o quadradinho (ou **Ctrl + M**) volta à janela grande.
- **Letras**: a aba **Lyrics**, à direita, mostra a letra da música que está tocando; o botão **Lyrics**, ao lado do **Mini** (ou **Ctrl + L**), abre a letra numa janela maior. Se a letra tem os tempos, o verso cantado fica destacado e um clique num verso pula para ele; **−** e **+** acertam o tempo quando ela sai adiantada ou atrasada. Se os tempos não batem com a música, desligue **Auto-scroll**: a letra dessa música fica parada, para você rolar à mão (o programa lembra disso para cada música). O programa procura primeiro no arquivo da música. Para procurar também no site gratuito lrclib.net, marque **Look online** (vem desligado, porque o site recebe o artista e o título da música). **Find others…** mostra outras versões e deixa corrigir ou colar a sua. As letras ficam guardadas na biblioteca; seus arquivos de música não mudam.
- **Achar uma música pela letra**: digite na busca **lyrics:** e as palavras que você lembra, na ordem em que são cantadas. **Library → Get lyrics for all songs…** procura as letras que faltam, uma música por vez (cerca de meia hora a cada mil músicas); dá para parar e continuar outro dia.
- **Aviso quando a música muda**: marque **View → Notify me when the song changes…** e, enquanto você usa outro programa, uma notificação sem som mostra a música e a capa.
- **Botões na barra de tarefas**: pare o mouse sobre o botão do musiclib na barra de tarefas e a miniatura da janela mostra anterior, tocar/pausar, próxima, uma música ao acaso (o dado) e mudo. Funciona também com a janela minimizada. O mudo fica ainda no alto-falante ao lado do volume; mexer no volume traz o som de volta.
- Botão direito numa música → *Show in Explorer* abre a pasta dela com o arquivo selecionado.
- **Álbuns e pastas**: no alto, ao lado de *Songs* e *Playlists*, as páginas **Albums** e **Folders** mostram a biblioteca por álbum e por pasta. Duplo clique abre na lista de músicas (**Show all songs** volta a todas). Em *Albums*, **Covers** troca a tabela por uma grade de capas; botão direito toca ou põe na fila. Álbuns com uma música só ficam de fora: marque **One-song albums** para vê-los (o filtro procura neles também).
- **Colunas**: botão direito no título de uma coluna (ou **View → Columns in the song list**) escolhe quais aparecem: álbum, ano, duração, data de adição, caminho do arquivo… Clique no título para ordenar e arraste-o para mudar a coluna de lugar (**Reset columns** volta ao padrão). Arraste a borda de um título para alargar a coluna: quando as colunas não cabem mais, aparece uma barra de rolagem horizontal embaixo da lista (ou use **Shift** + roda do mouse); **Fit the columns to the window**, no mesmo menu, faz tudo caber de novo. Para dividir o espaço entre a lista e o painel da direita, arraste a linha entre os dois; duplo clique nela volta à largura normal. Para ver só o que está no computador, marque **Local** no alto; a escolha fica para a próxima vez.
- **Barra de rolagem** ao lado das listas: clique nela para ir direto àquele ponto; ao arrastar, um balão mostra em que artista ou playlist você está.
- Botão direito numa música: *Play next*, *Add to queue*, *Play similar songs* (toca essa e depois as 50 mais parecidas; precisa do mapa), *Add to playlist*…
- A aba **History** (à direita) é o seu **histórico**: tudo o que você ouviu, da mais recente para a mais antiga. Duplo clique toca de novo; botão direito: *Play next*, *Add to queue* ou *Show in the song list*. *Clear history…* apaga o histórico (a contagem de reproduções de cada música continua). No terminal: `python -m musiclib history` (e `--days 30 --top` para as mais ouvidas do mês).

### 4.5 Fila e playlists suas

- A **página Playlists** mostra todas as playlists numa tabela grande: clique em **Playlists** no seletor *Songs | Playlists* (canto de cima, à esquerda) ou aperte **Ctrl + 2** (**Ctrl + 1** volta para as músicas). Cada linha mostra quantas músicas a playlist tem, quantas ainda não têm arquivo (*Missing*), a duração, quantas vezes as músicas dela foram ouvidas e quando foi a última, de onde ela veio e de quem é. Clique no título de uma coluna para ordenar; *Show* mostra só as suas, só as importadas ou só as inteligentes, e o campo *Filter* procura pelo nome ou dono. **Duplo clique** (ou **Enter**) abre a playlist na lista de músicas; **botão direito**: tocar, pôr na fila, baixar o que falta, exportar, postar no Discord, renomear (**F2**, só as suas), apagar (**Del**, também as importadas) ou atualizar do Spotify/YouTube. Selecione várias (Ctrl/Shift) para baixar todas de uma vez. O programa abre na página que você usou por último.

- A aba **Queue** (à direita) é a fila: arraste músicas de qualquer playlist para ela.
- **O programa continua de onde você parou:** ao abrir de novo, a janela volta do mesmo tamanho e no mesmo lugar, com a mesma playlist, *Shuffle* e *Repeat*, e a fila como estava; a música que tocava fica parada no ponto onde estava: aperte ▶ para continuar. Isso é salvo a cada meio minuto, então uma queda de luz perde pouco.
- **Playlists → New playlist…** (ou o botão **New…** na aba *Playlists*) cria uma playlist sua. A lista de músicas **continua como estava**, e a aba *Playlists* abre com a nova playlist marcada. Para colocar músicas nela, de qualquer um destes jeitos:
  1. selecione músicas na lista principal (Ctrl/Shift para várias) e clique em **Add selected songs**;
  2. arraste as músicas até o nome da playlist (as brancas são suas; as cinzas são importadas e não aceitam);
  3. botão direito nas músicas → *Add to playlist*.
- Na aba *Playlists*, botão direito numa playlist → **Open playlist** (abre) ou **Download playlist…** (baixa o que falta nela). Botão direito numa música → **Download song** (baixa só aquela). Há um filtro para achar playlists pelo nome ou dono.
- Em playlists suas dá para mudar a ordem arrastando (ou **Alt + ↑ / Alt + ↓**). Playlists importadas do Spotify/YouTube não dá para editar, mas dá para apagar (botão direito → *Delete…*); as músicas ficam na biblioteca, e importar de novo traz a playlist de volta.

### 4.6 Atalhos que funcionam com outro programa em foco

| Teclas | Ação |
|---|---|
| `Ctrl + Alt + ↑` | tocar / pausar |
| `Ctrl + Alt + →` | próxima |
| `Ctrl + Alt + ←` | anterior |
| `Ctrl + Alt + ↓` | música aleatória |

Dá para desligar em **Player → Global hotkeys**.

As **teclas de mídia** do teclado (tocar/pausar, próxima, anterior, parar) também controlam o musiclib enquanto ele está tocando. Para deixá-las com outros programas, desmarque **Player → The keyboard's media keys**.

Muitos teclados têm também uma **tecla que abre o player de música** (uma nota musical ou um disco, em geral **Fn** + uma tecla **F**). Marque **Player → The keyboard's media player key opens musiclib** e ela abre o musiclib, ou traz a janela de volta, mesmo com o programa fechado. Se a tecla já abre outro programa, o musiclib diz qual é e pergunta antes. Desmarque para a tecla voltar a abrir o que abria antes.

---

## 5. Outras coisas úteis

- **File → Backups…**: as cópias da biblioteca (uma por dia, as últimas sete). Dá para fazer uma na hora, guardar em outra pasta ou **restaurar** uma: a biblioteca volta a ser como era naquele dia, e a de agora também fica guardada, caso você queira desfazer. As músicas em si não são copiadas. Se a biblioteca estiver num disco diferente do da sua pasta de usuário, as cópias ficam em `musiclib-backups`, na pasta de usuário, para um disco queimado não levar as duas.
- **Library → Check files…**: confere os arquivos e mostra três listas. **Second copies**: músicas com mais de um arquivo (fica o melhor; os outros podem ir para a Lixeira). **Low quality**: 128 kbps ou menos. **Damaged**: vazios ou com o download pela metade. Nas duas últimas, **Download again…** baixa a música de novo, e o arquivo antigo só vai para a Lixeira se o novo for melhor. Nada acontece sem você escolher e confirmar.
- **Library → Find duplicates (by name)**: mostra músicas repetidas e pergunta antes de juntar.
- **Library → Relink loose files…**: junta arquivos soltos que são, na verdade, músicas que já estão na biblioteca, mesmo que o arquivo cite mais artistas que o Spotify.
- **Library → Forget deleted files (prune)…**: esquece os arquivos que você apagou. Depois mostra as músicas que ficaram sem nada (sem arquivo, sem link e em nenhuma playlist) e pergunta se pode tirá-las da lista. Se a mesma música ainda existe com outro nome, ela recebe as reproduções.
- **Online → Update playlist from Spotify/YouTube…**: atualiza uma playlist importada com as novidades.
- **Update all…**, na página *Playlists*: procura músicas novas em **todas** as playlists do Spotify e do YouTube e mostra a lista, para adicionar tudo ou só em algumas playlists. Para o Spotify não bloquear o seu computador, ele abre uma página por vez, com pausas (uns 6 minutos a cada 100 playlists). Dá para continuar usando o programa e para cancelar: da próxima vez ele continua de onde parou.
- **View → Stats dashboard (opens in browser)**: abre uma página com gráficos da sua biblioteca.
- **✦ Map** (`Ctrl+6`): um mapa das suas músicas (veja abaixo).
- **File → Export .m3u…**: exporta a playlist para outros players.
- **View → Switch dark / light theme**: tema claro/escuro (a barra de menus, os menus e os de botão direito acompanham o tema; a barra de título também, no Windows 11).

### O mapa das suas músicas (opcional)

Na página **✦ Map** (`Ctrl+6`). Cada música vira uma estrela, e as que soam parecidas ficam perto umas das outras.

**O jeito mais fácil:** cole um link do Spotify ou do YouTube na caixa do topo (música, álbum ou playlist), ou escreva `Artista - Música`, e clique em **Get it**. O musiclib pergunta uma vez só e faz o resto: baixa, procura a letra e coloca no mapa. Os três botões embaixo da caixa (**Songs**, **Lyrics**, **Map**) mostram em que passo está e fazem o que falta.

1. Na primeira vez, o musiclib mostra quanto precisa baixar (uns 50 MB) e pergunta antes. Se quiser também o mapa **pelas letras**, marque a caixinha (mais uns 290 MB).
2. Ele ouve um pedacinho de cada música. Com milhares de músicas isso demora, mas roda em segundo plano e dá para cancelar: da próxima vez continua de onde parou. Depois, as músicas novas entram em poucos segundos ao lado das mais parecidas, e as outras estrelas ficam no lugar.
3. Clique numa estrela para tocar a música; depois dela vem sempre a mais próxima. Arraste para girar e use a roda do mouse para chegar mais perto. **Full screen** abre o mapa em 3D.
4. Clique em **✦ Inside** na barra do player (ou `Ctrl+I`) para entrar na música que está tocando: ela continua tocando, a tela inteira se mexe com ela, e a letra passa flutuando. A roda do mouse muda o volume, **M** silencia, e mexer o mouse mostra uma barra com o nome da música, os botões e uma linha para avançar ou voltar (mais alta onde a música é mais cheia). A **estrela** (ou **L**) faz seguir músicas parecidas com a que está tocando, e as setas cruzadas (ou **S**) ligam o modo aleatório. O **?** nela mostra todas as teclas; **← →** pulam 5 segundos. **Esc** volta. Se o movimento te fizer mal, saia. Com o botão direito no **✦ Inside** (ou `Ctrl+Shift+I`), ela abre numa **janelinha**, que pode ficar por cima das outras; duplo clique nela enche a tela.
   Para achar uma música no mapa, clique nela (ou numa playlist, álbum ou pasta) com o botão direito → **Show on the map**. Com **Follow** marcado, o mapa vira para cada música que começa.
5. Lá dentro, **H** liga a sua webcam e as suas mãos passam a guiar: mova para puxar o espaço, feche a mão para segurar, abra os braços para abrir tudo. Serve qualquer câmera (**Shift+H** troca de câmera). Na primeira vez ele pergunta antes de baixar mais 22 MB. As imagens não são guardadas nem enviadas.
6. Seus próprios gatos podem passar flutuando: **Library > Your own cats inside a song** abre a pasta onde você coloca vídeos transparentes (`.webm`). **C** chama um deles, e ele também vem quando a letra tem uma palavra do nome do vídeo.

Deixe o musiclib aberto enquanto usa o mapa: é ele que manda as músicas. Nada sobre as suas músicas sai do seu computador. Precisa do ffmpeg e do Chrome ou do Edge.

### Mostrar o que está tocando no Discord (opcional)

Em **View → Show what I'm playing on Discord**. Na primeira vez ele pede um *Application ID*: crie um aplicativo grátis em <https://discord.com/developers/applications> (o nome que você der aparece como "Ouvindo ..."), copie o **Application ID** e cole. O Discord (programa de computador) precisa estar aberto. Detalhes no [README](../README.md#discord-now-playing-rich-presence).

---

## 6. Problemas comuns

| Problema | O que fazer |
|---|---|
| `python` não é reconhecido | Feche e reabra o PowerShell. Se continuar, reinstale o Python marcando **Add python.exe to PATH**. |
| O download falha dizendo que o `ffmpeg` não existe | Rode `winget install Gyan.FFmpeg`, feche e reabra o programa. |
| O YouTube pede "confirm you're not a bot" (ou a sua idade) | Na janela das músicas que não baixaram, clique em **Sign in to YouTube…** (ou **Download → YouTube sign-in…**) e depois em **Sign in with Firefox…**. Entre na sua conta na página do YouTube que abre no Firefox; o programa percebe sozinho. Clique em **Try the songs again**. Só precisa fazer uma vez. Se aparecer o botão **Get Deno…**, clique nele também: é um programa gratuito (uns 43 MB) de que os downloads com a sua conta precisam. Tentar de novo sem entrar também costuma funcionar. |
| A importação do Spotify falha | O Spotify às vezes muda a página. Confira se a playlist é pública e tente de novo mais tarde; atualize o programa (seção 7). |
| A playlist importa incompleta (ex.: 100 de 133 músicas) | O Spotify só entrega as primeiras 100 músicas na página; o resto é lido por um Edge invisível, via pacote `playwright`. Rode `pip install playwright` (ou `pip install -e .` de novo na pasta do programa), confirme que o **Microsoft Edge** está instalado e importe a playlist outra vez. |
| Não abre ao clicar duas vezes no `.bat` | Rode `python -m musiclib.gui` no PowerShell dentro da pasta e leia a mensagem de erro. |
| Apareceu "Something went wrong" embaixo | O programa continua funcionando. **Help → Error log** abre os detalhes (arquivo `musiclib.log`), úteis para pedir ajuda. |
| Os downloads pararam de funcionar (erro 403) | **Download → Update yt-dlp…** e, se ele pedir, feche e abra o programa. |
| Quero um perfil inteiro do Spotify | **File → Import Spotify profile URL…** (ou `python -m musiclib import-spotify-profile <link>`). O Spotify mostra só cerca de 10 playlists por perfil sem login. |

---

## 7. Atualizar o programa

- Se baixou o ZIP: baixe o ZIP novo e extraia **por cima** da pasta, mantendo o seu `library.db`.
- Se usou o Git:

```powershell
cd C:\musiclib
git pull
pip install -e ".[art,presence]"
```

A sua biblioteca é atualizada automaticamente na primeira vez que abrir.

---

## 8. Usar pelo terminal (opcional)

Tudo que o programa faz também existe em comandos. Alguns exemplos (dentro da pasta `C:\musiclib`):

```powershell
python -m musiclib import-spotify https://open.spotify.com/playlist/<id>
python -m musiclib scan "D:\Musicas"
python -m musiclib missing --playlist "Minha playlist"
python -m musiclib download "D:\Musicas\novas" --playlist "Minha playlist" --limit 20
python -m musiclib random --local --open
python -m musiclib --help
```

Playlists suas também podem ser montadas pelo terminal. As músicas são escritas `"Artista - Título"`, como o programa mostra (acentos e maiúsculas não importam):

```powershell
python -m musiclib playlist-new "Viagem"
python -m musiclib playlist-add "Viagem" "Cazuza - Exagerado" "Lulu Santos - Como uma Onda"
python -m musiclib playlist-remove "Viagem" "Cazuza - Exagerado"
python -m musiclib playlist-rename "Viagem" "Viagem 2026"
```

---

## 9. Privacidade e aviso legal

- O programa funciona **no seu computador**; nada é enviado para o autor. Ele só acessa o Spotify, o YouTube e (para a capa no Discord) o Spotify/iTunes quando você pede. Se você ligar a busca de letras, o artista e o título das músicas vão para o lrclib.net, e nada mais.
- O `library.db` guarda tudo (inclusive o endereço do webhook do Discord, se você usar). Não compartilhe esse arquivo.
- Use o musiclib para organizar música que você tem direito de usar e respeite os termos de serviço do YouTube e do Spotify.
