FROM python:3.12-slim
WORKDIR /app
COPY bot.py quest.py quest_config.json pairs.py pairs_config.json meet.py meet_config.json ./
COPY index.html ./
ENV PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["python", "bot.py"]
