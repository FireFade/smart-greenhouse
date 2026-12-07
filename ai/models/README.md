# MobileNetV2 для теплиці

| Параметр | Значення |
| --- | --- |
| Джерело | [Картка ONNX Model Zoo](https://raw.githubusercontent.com/onnx/models/main/validated/vision/classification/mobilenet/README.md), [файл mobilenetv2-12.onnx](https://media.githubusercontent.com/media/onnx/models/main/validated/vision/classification/mobilenet/model/mobilenetv2-12.onnx) |
| Ліцензія | Apache 2.0 |
| SHA-256 вихідного файла | `c0c3f76d93fa3fd6580652a45618618a220fced18babf65774ed169de0432ad5` |
| ONNX opset | 12 у вихідному файлі, 13 для int8 QDQ |
| Вхід | `input`, float32 N × 3 × 224 × 224, RGB після нормалізації ImageNet |
| Вихід | `output`, float32 N × 1000, оцінки класів ImageNet |
| Класи конвеєра | 0 якщо рослини в ділянці не видно, 1 якщо видно |

Класи теплиці визначаються за схожістю вихідного вектора з двома еталонами. Номери 0 і 1 тут задає конвеєр. [Опис експерименту](../../docs/inference.md)

Після підготовки `data/source.mp4` запустіть з кореня репозиторію.

```bash
python -m pip install -r ai/requirements.txt
python ai/detect.py --prepare
python ai/quantize.py
```

Перша команда з моделлю перевіряє SHA-256 і готує файл еталонів за відео. Друга створює локальну модель int8. Файли ONNX та еталони відтворюються цими командами.
