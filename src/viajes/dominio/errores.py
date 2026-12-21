class FuenteBloqueada(Exception):
    """La fuente mostró CAPTCHA, 429 o una página inesperada: hay que parar, no reintentar."""

    def __init__(self, fuente: str, motivo: str):
        super().__init__(f"{fuente} bloqueada: {motivo}")
        self.fuente = fuente
        self.motivo = motivo
