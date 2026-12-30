# Библиотеката на TinyASR (Apache 2.0) за втория модел за реч, вж. README:
#   docker build --output bgmasr-tiny tools/tinyasr
FROM rust:1-slim AS build
RUN apt-get update -q && apt-get install -yq --no-install-recommends git gcc-mingw-w64-x86-64 \
    && rustup target add x86_64-pc-windows-gnu
# Проверената версия; форматът на модела зависи от нея.
RUN git init -q /src && cd /src && git fetch -q --depth 1 https://github.com/dkaraush/tinyasr c2e03f26442ab2e4b9e14c3919a85eede2f86d84 && git checkout -q FETCH_HEAD
WORKDIR /src
ENV RUSTFLAGS="-C target-feature=+crt-static"
RUN cargo rustc --release --lib --features c-api --crate-type cdylib --target x86_64-pc-windows-gnu
ENV RUSTFLAGS=
RUN cargo rustc --release --lib --features c-api --crate-type cdylib

FROM scratch
COPY --from=build /src/target/x86_64-pc-windows-gnu/release/tinyasr.dll /src/target/release/libtinyasr.so /
