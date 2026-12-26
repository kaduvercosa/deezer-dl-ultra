# Imagem de validação/uso do deezer-dl-ultra (não publicada).
# Python alinhado ao a-Shell (3.13); o projeto suporta 3.10-3.15.
FROM python:3.13-slim

# FFmpeg: --verify-download, ReplayGain e espectro do inspect.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Usuário sem privilégios: config/credenciais e downloads moram na
# home dele, nunca como root.
RUN useradd --create-home --shell /usr/sbin/nologin deezer

# Só o necessário para construir o pacote (contexto pequeno; o
# .dockerignore também exclui testes/docs/.git).
WORKDIR /tmp/source
COPY pyproject.toml README.md MANIFEST.in ./
COPY deezer_dl ./deezer_dl

# [crypto] traz o backend de descriptografia já existente do
# programa (sem ele a imagem só faria catálogo/prévia e o download
# completo falharia com erro de backend). Login continua sendo da
# conta de quem roda: monte a pasta de config como volume, ex.:
#   docker run --rm -it -v deezer-config:/home/deezer/.config/deezer-dl-ultra \
#     -v "$PWD/Downloads:/home/deezer/Downloads" deezer-dl-ultra login
RUN pip install --no-cache-dir ".[crypto]" \
    && rm -rf /tmp/source

# Pontos de montagem já do usuário deezer: volume nomeado novo
# herda esta propriedade; sem isto nascia root e o login não salvava.
RUN mkdir -p /home/deezer/.config/deezer-dl-ultra /home/deezer/Downloads \
    && chown -R deezer:deezer /home/deezer/.config /home/deezer/Downloads

USER deezer
WORKDIR /home/deezer
ENTRYPOINT ["dzdl"]
