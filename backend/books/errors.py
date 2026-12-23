class ImportProblem(ValueError):
    def __init__(self, message, review_pages=None):
        super().__init__(message)
        self.review_pages = review_pages
