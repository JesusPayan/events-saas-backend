"""INV-ADV-02: marca como vencidos los apartados temporales de inventario.

Uso: python -m scripts.expire_inventory_holds
Solo limpieza de estado: un apartado deja de bloquear existencias en cuanto vence, aunque esta
tarea no se haya ejecutado. Seguro con varias instancias (SKIP LOCKED).
"""
import json

from app import create_app
from app.services.inventory_reservations import expire_holds


def main():
    app = create_app()
    with app.app_context():
        print(json.dumps({"expired": expire_holds()}))


if __name__ == '__main__':
    main()
