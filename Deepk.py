import vk_api
from vk_api.longpoll import VkLongPoll, VkEventType
import ollama
import fitz  # PyMuPDF
import re
import matplotlib.pyplot as plt
from io import BytesIO
import random
import time
import requests
import logging


# Название модели в Ollama
MODEL_NAME = "" 

# ВСТАВЬТЕ СЮДА ВАШ ТОКЕН VK
TOKEN = "" 


logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    datefmt='%H:%M:%S'
)
logger = logging.getLogger(__name__)

class VKMathBot:
    def __init__(self, token, model_name=MODEL_NAME):
        if not token:
            logger.error("Токен не указан!")
            raise ValueError("Необходимо указать токен ВКонтакте")
            
        self.token = token
        self.model_name = model_name
        self.vk = vk_api.VkApi(token=token)
        self.longpoll = VkLongPoll(self.vk)
        
        # Настройка matplotlib
        plt.rcParams['text.usetex'] = False
        plt.rcParams['mathtext.fontset'] = 'stix'
        plt.rcParams['font.family'] = 'STIXGeneral'
        
        logger.info(f"Бот инициализирован с моделью: {model_name}")

    def extract_text_from_pdf(self, file_url):
        try:
            logger.info("Скачивание PDF...")
            response = requests.get(file_url)
            response.raise_for_status()
            
            doc = fitz.open(stream=response.content, filetype="pdf")
            text = ""
            for page in doc:
                text += page.get_text()
            doc.close()
            
            logger.info(f"Извлечено символов: {len(text)}")
            return text if text else "Не удалось извлечь текст (возможно, это скан)."
        except Exception as e:
            logger.error(f"Ошибка чтения PDF: {str(e)}")
            return f"Ошибка обработки файла: {str(e)}"

    def find_latex_in_text(self, text):
        pattern = r'\$(.*?)\$|\\\[(.*?)\\\]'
        matches = re.findall(pattern, text, re.DOTALL)
        return [m[0] if m[0] else m[1] for m in matches if m[0] or m[1]]

    def render_latex_to_image(self, latex_code):
        try:
            fig, ax = plt.subplots(figsize=(5, 2), dpi=150)
            ax.text(0.5, 0.5, f'${latex_code}$', fontsize=18, ha='center', va='center')
            ax.axis('off')
            
            buf = BytesIO()
            plt.savefig(buf, format='png', bbox_inches='tight', transparent=True)
            plt.close(fig)
            buf.seek(0)
            return buf
        except Exception as e:
            logger.error(f"Ошибка рендеринга LaTeX: {e}")
            return None

    def query_ollama(self, prompt, system_context=""):
        try:
            messages = []
            if system_context:
                messages.append({'role': 'system', 'content': system_context})
            messages.append({'role': 'user', 'content': prompt})
            
            response = ollama.chat(model=self.model_name, messages=messages)
            return response['message']['content']
        except Exception as e:
            logger.error(f"Ошибка AI: {str(e)}")
            return "Извините, сейчас я не могу ответить (проблема с моделью)."

    def upload_image(self, user_id, image_buffer):
        try:
            # 1. Получаем адрес для загрузки
            upload_url = self.vk.method('photos.getMessagesUploadServer', {'peer_id': user_id})['upload_url']
            
            # 2. Загружаем файл
            response = requests.post(upload_url, files={'file': image_buffer})
            photo_data = response.json()
            
            if 'photo' not in photo_data:
                logger.error(f"Ошибка при загрузке фото: {photo_data}")
                return None
            
            # 3. Сохраняем фото на сервере ВК
            save_result = self.vk.method('photos.saveMessagesPhoto', {
                'photo': photo_data['photo'],
                'server': photo_data['server'],
                'hash': photo_data['hash']
            })
            
            if save_result:
                owner_id = save_result[0]['owner_id']
                photo_id = save_result[0]['id']
                return f"photo{owner_id}_{photo_id}"
            return None
            
        except Exception as e:
            logger.error(f"Критическая ошибка загрузки фото: {e}")
            return None

    def send_message(self, user_id, text, attachment=None):
        params = {
            'user_id': user_id,
            'message': text,
            'random_id': int(time.time() * 1000) + random.randint(0, 100000)
        }
        if attachment:
            params['attachment'] = attachment
        
        try:
            self.vk.method('messages.send', params)
        except vk_api.exceptions.ApiError as e:
            logger.error(f"Не удалось отправить сообщение: {e}")

    def run(self):
        logger.info("Бот запущен и ожидает сообщения...")
        for event in self.longpoll.listen():
            # Обрабатываем только новые личные сообщения
            if event.type == VkEventType.MESSAGE_NEW and event.to_me:
                user_id = event.user_id
                raw_text = event.text
                text = raw_text.lower()
                
                logger.info(f"Сообщение от {user_id}: {raw_text[:50]}...")

                response_text = ""
                attachment = None

                # 1. Обработка вложений (PDF)
                if event.attachments:
                    for attach in event.attachments:
                        if attach['type'] == 'doc':
                            doc_info = attach['doc']
                            # Проверяем расширение
                            if doc_info.get('ext', '').lower() == 'pdf':
                                response_text = "📄 PDF получен. Анализирую содержимое..."
                                self.send_message(user_id, response_text)
                                
                                pdf_text = self.extract_text_from_pdf(doc_info['url'])
                                prompt = f"Проанализируй этот текст из математического документа и кратко объясни суть:\n\n{pdf_text}"
                                ai_response = self.query_ollama(prompt)
                                self.send_message(user_id, ai_response)
                            else:
                                self.send_message(user_id, "Я понимаю только PDF файлы.")
                    # Если был файл, дальше не обрабатываем текст, чтобы не дублировать
                    continue 

                # 2. Обработка формул в тексте
                latex_matches = self.find_latex_in_text(raw_text)
                
                if latex_matches:
                    logger.info(f"Найдены формулы: {latex_matches}")
                    # Рендерим первую найденную формулу для примера
                    img_buf = self.render_latex_to_image(latex_matches[0])
                    if img_buf:
                        attachment = self.upload_image(user_id, img_buf)
                    
                    ai_prompt = f"Объясни математический смысл этой формулы или задачи: {raw_text}"
                    response_text = self.query_ollama(ai_prompt)
                else:
                    # Обычный чат
                    response_text = self.query_ollama(raw_text)

                # Отправляем итоговый ответ
                if response_text:
                    self.send_message(user_id, response_text, attachment)

if __name__ == "__main__":
    try:
        bot = VKMathBot(token=TOKEN, model_name=MODEL_NAME)
        bot.run()
    except KeyboardInterrupt:
        logger.info("Бот остановлен пользователем.")
    except Exception as e:
        logger.critical(f"Бот упал с ошибкой: {e}")