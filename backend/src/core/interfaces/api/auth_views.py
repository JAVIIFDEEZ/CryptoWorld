"""
auth_views.py — Identidad: registro, sesión, correo, contraseña y 2FA.

Por qué vive fuera de `views.py`
────────────────────────────────
`views.py` llegó a 4.042 líneas y 123 vistas, con una cabecera de 163 líneas de
imports que ninguna vista usa entera. El fichero ya decía que «las vistas nuevas
nacen en su propio módulo por contexto», y `admin_views.py` y `capacity_views.py`
siguen esa convención. Esto es el mismo corte aplicado hacia atrás, al bloque con
la frontera más limpia: identidad no comparte nada con mercado, señales ni
ejecución.

El coste que esto quita no es estético. En esta misma sesión, dos ramas tocando
`views.py` a la vez produjeron un merge con conflictos; un fichero de 4.000 líneas
que todo el mundo tiene que tocar es un punto de contención garantizado.

Qué se movió y qué no
─────────────────────
Las 17 clases se trasladaron VERBATIM: ni una línea de lógica cambió. Los rangos
se sacaron del AST, no a ojo, y los imports de este módulo son los 49 que el
bloque usa de verdad, deducidos recorriendo los nombres del árbol — no una copia
de la cabecera de 163.

Lo único que no es un traslado literal es este docstring.
"""

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import (
    AllowAny,
    IsAuthenticated,
)
from rest_framework.throttling import ScopedRateThrottle
from rest_framework_simplejwt.tokens import RefreshToken
from django.contrib.auth import authenticate
from core.interfaces.api.serializers import (
    RegisterSerializer,
    LoginSerializer,
    LogoutSerializer,
    VerifyEmailSerializer,
    UpdatePreferencesSerializer,
    ChangeEmailRequestSerializer,
    ChangeEmailConfirmSerializer,
    PasswordResetRequestSerializer,
    ResendVerificationRequestSerializer,
    PasswordResetConfirmSerializer,
    ChangePasswordSerializer,
    Enable2FASerializer,
    Disable2FASerializer,
    Verify2FALoginSerializer,
    DeleteAccountSerializer,
)
from core.application.use_cases.register_user import RegisterUserUseCase
from core.application.use_cases.logout import LogoutUseCase
from core.application.use_cases.verify_email import VerifyEmailUseCase
from core.application.use_cases.confirm_password_reset import ConfirmPasswordResetUseCase
from core.tasks import (
    dispatch_task,
    send_verification_email as send_verification_email_task,
    send_password_reset_email as send_password_reset_email_task,
)
from core.application.use_cases.change_password import ChangePasswordUseCase
from core.application.use_cases.setup_2fa import Setup2FAUseCase
from core.application.use_cases.enable_2fa import Enable2FAUseCase
from core.application.use_cases.disable_2fa import Disable2FAUseCase
from core.application.use_cases.verify_2fa_login import (
    Verify2FALoginUseCase,
    PreAuthToken,
)
from core.application.use_cases.delete_user_account import DeleteUserAccountUseCase
from core.application.dto.auth_dto import (
    RegisterUserInputDTO,
    LogoutInputDTO,
    VerifyEmailInputDTO,
    PasswordResetConfirmDTO,
    ChangePasswordDTO,
    Enable2FADTO,
    Disable2FADTO,
    Verify2FALoginDTO,
)
from core.infrastructure.persistence.repositories_impl import DjangoUserRepository
from core.infrastructure.persistence.models import User as UserModel
from core.domain.services.user_domain_service import UserDomainService


class RegisterView(APIView):
    """
    POST /api/auth/register — Registrar un nuevo usuario.

    Flujo:
      1. Validar datos de entrada con RegisterSerializer
      2. Construir DTO de entrada
      3. Delegar al caso de uso RegisterUserUseCase
      4. Enviar email de verificación
      5. Devolver respuesta 201 con datos del usuario creado
    """
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth_register"

    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        validated = serializer.validated_data

        user_repo = DjangoUserRepository()
        user_domain_service = UserDomainService(user_repo)
        use_case = RegisterUserUseCase(user_repo, user_domain_service)

        try:
            input_dto = RegisterUserInputDTO(
                email=validated["email"],
                username=validated["username"],
                password=validated["password"],
            )
            output_dto = use_case.execute(input_dto)

            # El repositorio crea el usuario sin contraseña;
            # la establecemos aquí usando el método del repositorio.
            user_repo.set_password(output_dto.id, validated["password"])

            # Enviar email de verificación de forma asíncrona (no bloquea la
            # respuesta HTTP); con fallback síncrono si no hay worker Celery.
            dispatch_task(send_verification_email_task, output_dto.id)

        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                "id": output_dto.id,
                "email": output_dto.email,
                "username": output_dto.username,
                "message": "Cuenta creada. Revisa tu email para verificarla.",
            },
            status=status.HTTP_201_CREATED,
        )


class LoginView(APIView):
    """
    POST /api/auth/login — Autenticar usuario y devolver tokens JWT.

    Si el usuario tiene 2FA activo, devuelve un token temporal (pre_auth_token)
    en lugar de los tokens completos. El cliente debe completar el segundo factor
    en POST /api/auth/2fa/login/.
    """
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth_login"

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        validated = serializer.validated_data

        user = authenticate(
            request,
            username=validated["email"],
            password=validated["password"],
        )

        if user is None:
            return Response(
                {"error": "Credenciales inválidas."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        if not user.is_active:
            return Response(
                {"error": "Cuenta desactivada."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Política de seguridad: no permitir login hasta verificar email
        if not user.is_email_verified:
            return Response(
                {
                    "error": "Debes verificar tu email antes de iniciar sesión.",
                    "error_code": "email_not_verified",
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        # Si 2FA está activo, emitir token temporal de pre-autenticación
        if user.is_2fa_enabled:
            pre_auth = PreAuthToken()
            pre_auth["user_id"] = user.pk
            return Response(
                {
                    "requires_2fa": True,
                    "pre_auth_token": str(pre_auth),
                },
                status=status.HTTP_200_OK,
            )

        # Sin 2FA: emitir tokens completos
        refresh = RefreshToken.for_user(user)

        return Response(
            {
                "access_token": str(refresh.access_token),
                "refresh_token": str(refresh),
                "user_id": user.pk,
                "email": user.email,
                "username": user.username,
                "is_admin": user.is_staff or user.is_superuser,
                "requires_2fa": False,
            },
            status=status.HTTP_200_OK,
        )


class LogoutView(APIView):
    """
    POST /api/auth/logout/ — Cerrar sesión añadiendo el refresh_token a la blacklist.
    No requiere access token válido: el propio refresh_token es prueba suficiente.
    Esto permite hacer logout aunque el access token ya haya expirado.
    """
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = LogoutSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        try:
            LogoutUseCase().execute(
                LogoutInputDTO(refresh_token=serializer.validated_data["refresh_token"])
            )
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response({"message": "Sesión cerrada correctamente."}, status=status.HTTP_200_OK)


class MeView(APIView):
    """
    GET   /api/auth/me/ — Devolver los datos del usuario autenticado.
    PATCH /api/auth/me/ — Actualizar nombre de usuario y preferencias de
                          cuenta (moneda, notificaciones). El email tiene
                          su propio flujo seguro en /auth/change-email/.
    """
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _serialize(user) -> dict:
        from core.application.use_cases.recovery_codes import remaining_recovery_codes

        return {
            "id": user.pk,
            "email": user.email,
            "pending_email": user.pending_email,
            "username": user.username,
            "is_active": user.is_active,
            "is_email_verified": user.is_email_verified,
            "is_2fa_enabled": user.is_2fa_enabled,
            "is_admin": user.is_staff or user.is_superuser,
            "date_joined": user.date_joined.isoformat(),
            "preferred_currency": user.preferred_currency,
            "notify_price_alerts": user.notify_price_alerts,
            "notify_market_digest": user.notify_market_digest,
            "notify_risk_digest": user.notify_risk_digest,
            "recovery_codes_remaining": (
                remaining_recovery_codes(user) if user.is_2fa_enabled else 0
            ),
        }

    def get(self, request):
        return Response(self._serialize(request.user), status=status.HTTP_200_OK)

    def patch(self, request):
        serializer = UpdatePreferencesSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        user = request.user
        validated = serializer.validated_data

        # Unicidad del username: se comprueba aquí porque el serializer
        # no conoce al usuario actual (hay que excluirlo de la búsqueda)
        new_username = validated.get("username")
        if new_username and (
            UserModel.objects.filter(username__iexact=new_username)
            .exclude(pk=user.pk)
            .exists()
        ):
            return Response(
                {"error": "El nombre de usuario ya está en uso."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        updated_fields = []
        for field, value in validated.items():
            setattr(user, field, value)
            updated_fields.append(field)
        user.save(update_fields=updated_fields)

        return Response(self._serialize(user), status=status.HTTP_200_OK)


class ChangeEmailRequestView(APIView):
    """
    POST /api/auth/change-email/ — Solicitar el cambio de email.

    Requiere la contraseña actual. Guarda la nueva dirección como
    pendiente y envía el enlace de confirmación AL NUEVO correo; el
    email de login no cambia hasta que se confirme.
    """
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth_change_email"

    def post(self, request):
        from core.application.use_cases.change_email import RequestEmailChangeUseCase
        from core.tasks import send_email_change_email as send_email_change_task

        serializer = ChangeEmailRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        v = serializer.validated_data
        try:
            RequestEmailChangeUseCase().execute(
                user_id=request.user.pk,
                new_email=v["new_email"],
                password=v["password"],
            )
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        dispatch_task(send_email_change_task, request.user.pk)

        return Response(
            {
                "message": (
                    "Te hemos enviado un enlace de confirmación a la nueva "
                    "dirección. Tu email actual sigue activo hasta que confirmes."
                ),
                "pending_email": request.user.pending_email,
            },
            status=status.HTTP_200_OK,
        )


class ChangeEmailConfirmView(APIView):
    """
    POST /api/auth/change-email/confirm/ — Confirmar el cambio con el
    token recibido en el nuevo correo. No requiere sesión: el usuario
    puede abrir el enlace desde cualquier dispositivo.
    """
    permission_classes = [AllowAny]

    def post(self, request):
        from core.application.use_cases.change_email import ConfirmEmailChangeUseCase

        serializer = ChangeEmailConfirmSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        try:
            new_email = ConfirmEmailChangeUseCase().execute(
                serializer.validated_data["token"]
            )
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {"message": f"Email actualizado correctamente a {new_email}."},
            status=status.HTTP_200_OK,
        )


class VerifyEmailView(APIView):
    """
    GET /api/auth/verify-email/?uid=xxx&token=xxx
    Confirmar dirección de email usando el link enviado por correo.
    """
    permission_classes = [AllowAny]

    def get(self, request):
        serializer = VerifyEmailSerializer(data=request.query_params)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        try:
            VerifyEmailUseCase().execute(
                VerifyEmailInputDTO(
                    token=serializer.validated_data["token"],
                )
            )
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {"message": "Email verificado correctamente."},
            status=status.HTTP_200_OK,
        )


class ResendVerificationEmailView(APIView):
    """
    POST /api/auth/verify-email/resend/ — Reenviar email de verificación.
    No requiere autenticación para no bloquear el flujo cuando se exige
    email verificado antes de permitir login.
    """
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth_resend_verification"

    def post(self, request):
        serializer = ResendVerificationRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        # Respuesta indistinguible para evitar enumeración de emails.
        from core.infrastructure.persistence.models import User as UserModel
        user = UserModel.objects.filter(email=serializer.validated_data["email"]).first()
        if user and not user.is_email_verified:
            dispatch_task(send_verification_email_task, user.pk)

        return Response(
            {"message": "Si el email existe y no está verificado, recibirás un enlace."},
            status=status.HTTP_200_OK,
        )


class PasswordResetRequestView(APIView):
    """
    POST /api/auth/password-reset/ — Solicitar link de recuperación por email.
    No requiere autenticación. No revela si el email existe.
    """
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth_password_reset"

    def post(self, request):
        serializer = PasswordResetRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        # Enviar email de forma asíncrona (no revela si el email existe)
        dispatch_task(send_password_reset_email_task, serializer.validated_data["email"])

        # Respuesta siempre igual para no revelar si el email existe
        return Response(
            {"message": "Si el email existe, recibirás un enlace de recuperación."},
            status=status.HTTP_200_OK,
        )


class PasswordResetConfirmView(APIView):
    """
    POST /api/auth/password-reset/confirm/ — Establecer nueva contraseña con el token del email.
    """
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        v = serializer.validated_data
        try:
            ConfirmPasswordResetUseCase().execute(
                PasswordResetConfirmDTO(
                    uid=v["uid"],
                    token=v["token"],
                    new_password=v["new_password"],
                )
            )
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {"message": "Contraseña restablecida correctamente."},
            status=status.HTTP_200_OK,
        )


class ChangePasswordView(APIView):
    """
    POST /api/auth/change-password/ — Cambiar contraseña estando autenticado.
    Requiere la contraseña actual como verificación adicional.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = ChangePasswordSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        v = serializer.validated_data
        try:
            ChangePasswordUseCase().execute(
                ChangePasswordDTO(
                    user_id=request.user.pk,
                    current_password=v["current_password"],
                    new_password=v["new_password"],
                )
            )
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {"message": "Contraseña cambiada correctamente."},
            status=status.HTTP_200_OK,
        )


# ── 2FA Views ──────────────────────────────────────────────────────

class Setup2FAView(APIView):
    """
    POST /api/auth/2fa/setup/ — Iniciar configuración de 2FA.

    Devuelve el secreto TOTP y el QR en base64 para que el usuario
    escanee con Google Authenticator / Authy.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        try:
            output_dto = Setup2FAUseCase().execute(request.user.pk)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                "totp_secret": output_dto.totp_secret,
                "qr_code_uri": output_dto.qr_code_uri,
                "qr_code_base64": output_dto.qr_code_base64,
                "message": (
                    "Escanea el QR con tu app autenticadora y luego "
                    "confirma con POST /api/auth/2fa/enable/."
                ),
            },
            status=status.HTTP_200_OK,
        )


class Enable2FAView(APIView):
    """
    POST /api/auth/2fa/enable/ — Activar 2FA confirmando el primer código TOTP.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = Enable2FASerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        try:
            recovery_codes = Enable2FAUseCase().execute(
                Enable2FADTO(
                    user_id=request.user.pk,
                    totp_code=serializer.validated_data["totp_code"],
                )
            )
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                "message": "2FA activado correctamente.",
                # Única vez que los códigos viajan en claro: el cliente debe
                # mostrarlos y pedir al usuario que los guarde.
                "recovery_codes": recovery_codes,
            },
            status=status.HTTP_200_OK,
        )


class Disable2FAView(APIView):
    """
    POST /api/auth/2fa/disable/ — Desactivar 2FA (requiere código TOTP vigente).
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = Disable2FASerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        try:
            Disable2FAUseCase().execute(
                Disable2FADTO(
                    user_id=request.user.pk,
                    totp_code=serializer.validated_data["totp_code"],
                )
            )
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {"message": "2FA desactivado correctamente."},
            status=status.HTTP_200_OK,
        )


class Regenerate2FARecoveryCodesView(APIView):
    """
    POST /api/auth/2fa/recovery-codes/ — Regenerar códigos de recuperación.

    Requiere un código TOTP vigente (no basta la sesión: evita que un
    atacante con sesión secuestrada se lleve códigos nuevos). Invalida
    todos los códigos anteriores. Devuelve también cuántos quedaban.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        import pyotp
        from core.application.use_cases.recovery_codes import generate_recovery_codes

        serializer = Enable2FASerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        user = request.user
        if not user.is_2fa_enabled or not user.totp_secret:
            return Response(
                {"error": "2FA no está activado en esta cuenta."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        totp = pyotp.TOTP(user.totp_secret)
        if not totp.verify(serializer.validated_data["totp_code"], valid_window=1):
            return Response(
                {"error": "Código TOTP incorrecto."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        codes = generate_recovery_codes(user)
        return Response(
            {
                "message": "Códigos de recuperación regenerados. Los anteriores ya no son válidos.",
                "recovery_codes": codes,
            },
            status=status.HTTP_200_OK,
        )


class Verify2FALoginView(APIView):
    """
    POST /api/auth/2fa/login/ — Segunda fase del login con 2FA.

    Recibe el pre_auth_token (obtenido del login normal) y el código TOTP.
    Si ambos son válidos, devuelve los tokens JWT completos.
    """
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth_2fa"

    def post(self, request):
        serializer = Verify2FALoginSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        v = serializer.validated_data
        try:
            output_dto = Verify2FALoginUseCase().execute(
                Verify2FALoginDTO(
                    pre_auth_token=v["pre_auth_token"],
                    totp_code=v.get("totp_code", ""),
                    recovery_code=v.get("recovery_code", ""),
                )
            )
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_401_UNAUTHORIZED)

        return Response(
            {
                "access_token": output_dto.access_token,
                "refresh_token": output_dto.refresh_token,
                "user_id": output_dto.user_id,
                "email": output_dto.email,
                "username": output_dto.username,
                "is_admin": output_dto.is_admin,
            },
            status=status.HTTP_200_OK,
        )

# ── Baja de cuenta ─────────────────────────────────────────────────

class DeleteAccountView(APIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request):
        serializer = DeleteAccountSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        user = authenticate(
            request,
            username=request.user.email,
            password=serializer.validated_data['password'],
        )
        if user is None:
            return Response({'error': 'Contraseña incorrecta.'}, status=status.HTTP_400_BAD_REQUEST)

        repo = DjangoUserRepository()
        use_case = DeleteUserAccountUseCase(repo)
        result = use_case.execute(request.user.id)

        if result.get('success'):
            return Response(status=status.HTTP_204_NO_CONTENT)
        return Response({'error': result.get('error')}, status=status.HTTP_400_BAD_REQUEST)
