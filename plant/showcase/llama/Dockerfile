# 사내 추론 서버(llama.cpp llama-server, CPU)를 고정 태그 b13171의 소스에서 빌드한다(AI 04 5.2절, 시연 PC의 Vulkan 판과 같은 태그).
# - 소스 묶음은 sha256을 대조한 뒤에만 쓴다(시연 PC에서 받은 묶음의 해시, hub/README.md "실측 기록 L4").
# - 웹 화면·HTTPS·미리 만든 UI 내려받기를 모두 끄고 llama-server 하나만 만든다(빌드 중 그 밖의 내려받기 없음).
# - CPU 변형을 모두 만들어 실행 때 고른다(GGML_BACKEND_DL + GGML_CPU_ALL_VARIANTS, llama.cpp .devops/cpu.Dockerfile과 같은 방식).
#   t3.xlarge(인텔 제온)에서 AVX2·AVX-512를 실행 때 알아서 쓴다.
# - 모델 파일은 이미지에 넣지 않는다. 실행 때 읽기 전용 볼륨으로 붙이고, entrypoint가 sha256을 대조한 뒤에만 띄운다.
#
#   docker build -t plant-showcase-llama:b13171 plant/showcase/llama
ARG UBUNTU=ubuntu:24.04@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391

FROM ${UBUNTU} AS build
ARG LLAMA_TAG=b13171
ARG LLAMA_SRC_SHA256=87436fb8d5c089eb4949cb6cc5374108dfb30617b9f57cf4f886295cc4133499
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential cmake curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /src
RUN curl -fsSL -o src.tgz "https://github.com/ggml-org/llama.cpp/archive/refs/tags/${LLAMA_TAG}.tar.gz" \
 && echo "${LLAMA_SRC_SHA256}  src.tgz" | sha256sum -c - \
 && tar -xzf src.tgz --strip-components=1 && rm src.tgz
RUN cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \
      -DGGML_NATIVE=OFF -DGGML_BACKEND_DL=ON -DGGML_CPU_ALL_VARIANTS=ON \
      -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF \
      -DLLAMA_OPENSSL=OFF \
 && cmake --build build --target llama-server -j "$(nproc)" \
 && mkdir -p /out/lib \
 && cp build/bin/llama-server /out/ \
 && find build -name "*.so*" -exec cp -P {} /out/lib/ \;

FROM ${UBUNTU}
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgomp1 \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd -g 10600 llm && useradd -u 10600 -g llm -M -s /usr/sbin/nologin llm
# 백엔드 라이브러리(libggml-cpu-*.so)는 실행 파일 옆에서 찾는다
COPY --from=build /out/lib/ /opt/llama/
COPY --from=build /out/llama-server /opt/llama/llama-server
COPY entrypoint.sh /opt/llama/entrypoint.sh
RUN chmod 0555 /opt/llama/entrypoint.sh /opt/llama/llama-server
ENV LD_LIBRARY_PATH=/opt/llama
USER llm
ENTRYPOINT ["/opt/llama/entrypoint.sh"]
