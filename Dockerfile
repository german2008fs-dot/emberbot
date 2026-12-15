FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir pillow==11.0.0
COPY bot.py quest.py quest_config.json pairs.py pairs_config.json meet.py meet_config.json raskroy.py raskroy_config.json ./
COPY assets ./assets
COPY index.html ./
ENV PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["python", "bot.py"]
