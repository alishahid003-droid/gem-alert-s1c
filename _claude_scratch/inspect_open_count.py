from dotenv import load_dotenv
load_dotenv()
import inspect
import executor.books as books

print("=== open_count source ===")
print(inspect.getsource(books.open_count))
