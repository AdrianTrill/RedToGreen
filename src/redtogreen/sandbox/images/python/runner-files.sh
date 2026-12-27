# Steps in GitHub Actions pass values on by writing to files. Bash reads this script before every
# command (see BASH_ENV), so later steps find the variables and folders that earlier ones left.

if [ -s "$GITHUB_ENV" ]; then
    while IFS= read -r line || [ -n "$line" ]; do
        if [[ $line =~ ^([A-Za-z_][A-Za-z0-9_]*)\<\<(.+)$ ]]; then
            name=${BASH_REMATCH[1]} end=${BASH_REMATCH[2]} value=
            while IFS= read -r part && [ "$part" != "$end" ]; do value+=$part$'\n'; done
            export "$name=${value%$'\n'}"
        elif [[ $line =~ ^([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]]; then
            export "${BASH_REMATCH[1]}=${BASH_REMATCH[2]}"
        fi
    done < "$GITHUB_ENV"
    unset line name end value part
fi

if [ -s "$GITHUB_PATH" ]; then
    while IFS= read -r folder || [ -n "$folder" ]; do
        case ":$PATH:" in *":$folder:"*) ;; *) PATH=$folder:$PATH ;; esac
    done < "$GITHUB_PATH"
    unset folder
fi
