/// Fill these four values from your Firebase project (see the setup notes).
/// They identify your app to Firebase; they are not secrets.
/// While any of them is empty, the app works normally but without push notifications.
const firebaseApiKey = ''; //     google-services.json -> client[0].api_key[0].current_key
const firebaseAppId = ''; //      google-services.json -> client[0].client_info.mobilesdk_app_id
const firebaseSenderId = ''; //   google-services.json -> project_info.project_number
const firebaseProjectId = ''; //  google-services.json -> project_info.project_id

bool get firebaseConfigured =>
    firebaseApiKey.isNotEmpty &&
    firebaseAppId.isNotEmpty &&
    firebaseSenderId.isNotEmpty &&
    firebaseProjectId.isNotEmpty;
