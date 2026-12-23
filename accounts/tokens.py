from django.contrib.auth.tokens import PasswordResetTokenGenerator


class UsernameResetTokenGenerator(PasswordResetTokenGenerator):
    key_salt = 'accounts.tokens.UsernameResetTokenGenerator'

    def _make_hash_value(self, user, timestamp):
        return super()._make_hash_value(user, timestamp) + user.get_username()


username_reset_token = UsernameResetTokenGenerator()
