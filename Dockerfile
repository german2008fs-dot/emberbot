FROM python:3.12-slim
WORKDIR /app
COPY bot.py quest.py quest_config.json ./
COPY index.html ./
ENV PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["python", "bot.py"]
