FROM alpine:3.21 AS build

WORKDIR /polestar-clickhouse

COPY requirements.txt ./

RUN apk add --update --no-cache python3 python3-dev py3-pip git && \
    pip install --no-cache-dir --break-system-packages -r requirements.txt

COPY polestar.py events.py schema.py tables.sql ./

FROM alpine:3.21

WORKDIR /polestar-clickhouse

COPY --from=build /polestar-clickhouse/polestar.py /polestar-clickhouse/events.py /polestar-clickhouse/schema.py /polestar-clickhouse/tables.sql ./
COPY --from=build /usr/lib/python3.12/site-packages/ /usr/lib/python3.12/site-packages/

RUN apk add --update --no-cache python3 tzdata

ENTRYPOINT [ "python3", "-u", "polestar.py" ]
