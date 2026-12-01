FROM python:3.15

RUN curl -fsSL https://uploader.codecov.io/latest/linux/codecov > /usr/local/bin/codecov \
    && chmod +x /usr/local/bin/codecov

RUN pip install poetry==2.5.2
RUN poetry config virtualenvs.create false

COPY pyproject.toml poetry.lock /tmp/

RUN cd /tmp \
    && poetry install --no-root -E webserver
