from dotenv import load_dotenv
load_dotenv()
import inspect
import executor.books as books

print("=== is_live_armed source ===")
print(inspect.getsource(books.is_live_armed))
