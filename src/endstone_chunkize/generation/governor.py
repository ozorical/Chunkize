SEVERE_LOAD = 1.3
HEADROOM = 0.8


class Governor:
    def __init__(self, low, high, target_mspt):
        self.low = low
        self.high = high
        self.target_mspt = target_mspt
        self.ceiling = high
        self.limit = low
        self.ramping = True

    def observe(self, mspt):
        if mspt > self.target_mspt:
            self.ramping = False
            if mspt > self.target_mspt * SEVERE_LOAD:
                self.limit //= 2
            else:
                self.limit -= 1
        elif mspt < self.target_mspt * HEADROOM:
            if self.limit >= self.ceiling and self.ceiling < self.high:
                self.ceiling += 1
            self.limit = self.limit * 2 if self.ramping else self.limit + 1
        self.limit = min(max(self.low, self.limit), self.ceiling)
        return self.limit

    def area_limit_reached(self, occupied):
        self.ceiling = occupied
        self.limit = min(self.limit, occupied)
