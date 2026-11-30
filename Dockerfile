FROM mcr.microsoft.com/dotnet/sdk:10.0
RUN apt-get update \
    && apt-get install -y --no-install-recommends libfontconfig1 libuuid1 libfreetype6 python3 \
    && apt-get clean
WORKDIR /repro
COPY global.json NuGet.Config benchmark.py ./
COPY src/ src/
ENTRYPOINT ["python3", "benchmark.py", "run"]
CMD ["--output", "/results"]
