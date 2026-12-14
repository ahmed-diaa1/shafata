FROM python:3.11-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
EXPOSE 8765
# جوه الكونتينر لازم يسمع على كل الواجهات. اعمل publish للبورت على 127.0.0.1 بس:
#   docker run -p 127.0.0.1:8765:8765 shafata
ENV SHAFATA_HOST=0.0.0.0

# شغّل بالديمو افتراضياً، غيّر الأمر حسب الحاجة
CMD ["python", "shafata.py", "--demo"]
